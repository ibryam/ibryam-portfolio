// Serves the static site and relays chatbot notifications to Telegram:
// HuggingFace Spaces cannot reach api.telegram.org, Cloudflare can.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/api/notify") return relayToTelegram(request, env);
    return env.ASSETS.fetch(request);
  },
};

async function relayToTelegram(request, env) {
  if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
  if (!env.NOTIFY_SECRET || request.headers.get("X-Notify-Secret") !== env.NOTIFY_SECRET) {
    return new Response("Forbidden", { status: 403 });
  }
  let text;
  try {
    ({ text } = await request.json());
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }
  if (typeof text !== "string" || !text || text.length > 4096) {
    return new Response("text must be a non-empty string of at most 4096 chars", { status: 400 });
  }
  const telegram = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text, parse_mode: "HTML", disable_web_page_preview: true }),
  });
  return new Response(await telegram.text(), {
    status: telegram.status,
    headers: { "content-type": "application/json" },
  });
}
