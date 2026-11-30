import asyncio
import time
import uuid
from contextlib import asynccontextmanager

import requests as http_requests
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv(override=True)

from agent import chat as agent_chat
from evaluator import evaluate
from memory import (
    init_db, get_unknown_questions, mark_question_answered,
    get_conversation, get_session_lead, count_session_unknown_questions,
)
from rag import init_rag
from tools import _telegram, _notify, log_analytics


# ── Conversation summaries: one Telegram message per conversation, sent once it goes quiet ──

_SUMMARY_IDLE_SECONDS = 180
_SUMMARY_ANSWER_CHARS = 400
_active_sessions: dict[str, tuple[float, str]] = {}  # session_id -> (last activity, client ip)
_reported_counts: dict[str, int] = {}  # session_id -> messages already sent in a summary


def _client_ip(request: Request) -> str:
    return (
        request.headers.get("CF-Connecting-IP")
        or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )


def _format_transcript(messages: list[dict]) -> str:
    lines = []
    for m in messages:
        if m["role"] == "user":
            lines.append(f"\n🧑 {m['content']}")
        else:
            answer = m["content"]
            if len(answer) > _SUMMARY_ANSWER_CHARS:
                answer = answer[:_SUMMARY_ANSWER_CHARS] + "…"
            lines.append(f"🤖 {answer}")
    return "\n".join(lines)


def _location(ip: str) -> str:
    try:
        geo = http_requests.get(f"http://ip-api.com/json/{ip}?fields=status,country,regionName,city", timeout=4).json()
    except Exception as e:
        print(f"[summary] geo lookup failed: {e}")
        return "Unknown"
    if geo.get("status") != "success":
        return "Unknown"
    return ", ".join(filter(None, [geo.get("city"), geo.get("regionName"), geo.get("country")]))


def _send_summary(session_id: str, ip: str, send=_notify) -> None:
    messages = get_conversation(session_id)
    already_sent = _reported_counts.get(session_id, 0)
    new_messages = messages[already_sent:]
    if not new_messages:
        return
    _reported_counts[session_id] = len(messages)

    lead = get_session_lead(session_id)
    contact = f"{lead['name']} <{lead['email']}>" if lead else "no email left"
    questions = sum(1 for m in new_messages if m["role"] == "user")
    title = "ibryam.com — Conversation" + (" (continued)" if already_sent else "")
    header = (
        f"📍 {_location(ip)}\n"
        f"📧 {contact}\n"
        f"💬 {questions} question(s), {count_session_unknown_questions(session_id)} unknown\n"
        f"Session: {session_id[:8]}"
    )
    send(title, header + "\n" + _format_transcript(new_messages))


async def _summary_loop() -> None:
    while True:
        await asyncio.sleep(30)
        now = time.monotonic()
        idle = [sid for sid, (ts, _) in _active_sessions.items() if now - ts >= _SUMMARY_IDLE_SECONDS]
        for sid in idle:
            _, ip = _active_sessions.pop(sid)
            try:
                await asyncio.to_thread(_send_summary, sid, ip)
            except Exception as e:
                print(f"[summary] failed for {sid[:8]}: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("[startup] initialising database…")
    init_db()
    print("[startup] initialising RAG vector store…")
    init_rag()
    print("[startup] warming up embedding model…")
    from rag import retrieve_context
    retrieve_context("data engineer experience skills")
    print("[startup] ready.")
    summary_task = asyncio.create_task(_summary_loop())
    yield
    summary_task.cancel()
    _flush_summaries()


def _flush_summaries() -> None:
    # HF Spaces restarts start from a fresh disk, so pending summaries can't be persisted —
    # send them synchronously on shutdown instead (the queue worker thread may not drain in time).
    for sid, (_, ip) in list(_active_sessions.items()):
        try:
            _send_summary(sid, ip, send=_telegram)
        except Exception as e:
            print(f"[summary] shutdown flush failed for {sid[:8]}: {e}")
    _active_sessions.clear()


app = FastAPI(title="Ibryam AI Chatbot", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://ibryam.com",
        "https://www.ibryam.com",
        "http://localhost",
        "http://127.0.0.1",
        "http://localhost:5500",  # VS Code Live Server
        "null",                   # local file:// opens
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str
    session_id: str = ""
    history: list[dict] | None = None  # optional in-memory history override


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    eval_decision: str = "APPROVED"
    eval_confidence: int = 100


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/admin/test-telegram")
async def test_telegram():
    import os
    token = os.getenv("TELEGRAM_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return {"token_set": bool(token), "chat_id_set": bool(chat_id), "error": "credentials missing in env"}
    result = _telegram("ibryam.com — HF Space Test", "Synchronous test from HF Space backend.")
    return {"token_set": True, "chat_id_set": True, "telegram_result": result}


@app.get("/admin/unknown-questions")
async def unknown_questions(unanswered_only: bool = True):
    return {"questions": get_unknown_questions(unanswered_only=unanswered_only)}


@app.post("/admin/unknown-questions/{question_id}/answered")
async def mark_answered(question_id: int):
    mark_question_answered(question_id)
    return {"marked": True, "id": question_id}


def _evaluate_and_log(session_id: str, message: str, rag_chunks: list, reply: str, meta: dict, latency_ms: int) -> None:
    verdict = evaluate(message, rag_chunks, reply)
    if verdict["decision"] == "REJECTED":
        print(f"[eval] REJECTED ({verdict['confidence']}%) — {verdict['reason']}")
    log_analytics({
        "kind": "chat_turn", "session_id": session_id, "question": message, "answer": reply,
        "category": verdict["category"], "language": verdict["language"], "is_unknown": meta["is_unknown"],
        "tools": meta["tools"], "latency_ms": latency_ms, "model": meta["model"],
        "input_tokens": meta["input_tokens"], "output_tokens": meta["output_tokens"],
        "eval_decision": verdict["decision"], "eval_reason": verdict["reason"], "error": meta["error"],
    })


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request, background_tasks: BackgroundTasks):
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="message cannot be empty")

    session_id = req.session_id or str(uuid.uuid4())

    started = time.monotonic()
    reply, rag_chunks, meta = agent_chat(
        message=req.message,
        session_id=session_id,
        history=req.history,
    )
    latency_ms = int((time.monotonic() - started) * 1000)

    _active_sessions[session_id] = (time.monotonic(), _client_ip(request))

    # Evaluation + permanent logging run after the response is returned — zero added latency
    background_tasks.add_task(_evaluate_and_log, session_id, req.message, rag_chunks, reply, meta, latency_ms)

    return ChatResponse(reply=reply, session_id=session_id)
