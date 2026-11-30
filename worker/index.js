// Serves the static site, relays chatbot notifications to Telegram (HuggingFace Spaces
// cannot reach api.telegram.org), records analytics in D1, and sends the daily report.
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/api/notify") return relayToTelegram(request, env);
    if (url.pathname === "/api/e") return recordBrowserEvent(request, env, ctx);
    if (url.pathname === "/api/log") return recordServerLog(request, env);
    return env.ASSETS.fetch(request);
  },

  async scheduled(_event, env, ctx) {
    ctx.waitUntil(sendDailyReport(env));
  },
};

// ── Telegram ────────────────────────────────────────────────────────────────

async function sendTelegram(env, text) {
  return fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ chat_id: env.TELEGRAM_CHAT_ID, text, parse_mode: "HTML", disable_web_page_preview: true }),
  });
}

const escapeHtml = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function hasServerSecret(request, env) {
  return Boolean(env.NOTIFY_SECRET) && request.headers.get("X-Notify-Secret") === env.NOTIFY_SECRET;
}

async function relayToTelegram(request, env) {
  if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
  if (!hasServerSecret(request, env)) return new Response("Forbidden", { status: 403 });
  let text;
  try {
    ({ text } = await request.json());
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }
  if (typeof text !== "string" || !text || text.length > 4096) {
    return new Response("text must be a non-empty string of at most 4096 chars", { status: 400 });
  }
  const telegram = await sendTelegram(env, text);
  return new Response(await telegram.text(), {
    status: telegram.status,
    headers: { "content-type": "application/json" },
  });
}

// ── Browser analytics (/api/e) ──────────────────────────────────────────────

const EVENT_TYPES = new Set(["page_view", "click", "chat_open", "engagement"]);
const ALLOWED_ORIGINS = /^https:\/\/(www\.)?ibryam\.com$|^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/;
const BOT_UA = /bot|crawl|spider|slurp|headless|lighthouse|preview|facebookexternalhit|embedly|curl|wget|python-requests|httpclient/i;
const MAX_BODY = 8192;

const clip = (value, max) => (value == null ? null : String(value).slice(0, max));

async function sha256Hex(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function parseUserAgent(ua) {
  const browser = /Edg\//.test(ua) ? "Edge" : /OPR\//.test(ua) ? "Opera" : /Firefox\//.test(ua) ? "Firefox"
    : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Other";
  const os = /Windows/.test(ua) ? "Windows" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS X/.test(ua) ? "macOS"
    : /Android/.test(ua) ? "Android" : /Linux/.test(ua) ? "Linux" : "Other";
  const device = /iPad|Tablet/.test(ua) ? "tablet" : /Mobi|Android|iPhone/.test(ua) ? "mobile" : "desktop";
  return { browser, os, device };
}

function countryName(code) {
  try {
    return code ? new Intl.DisplayNames(["en"], { type: "region" }).of(code) : null;
  } catch {
    return code;
  }
}

async function recordBrowserEvent(request, env, ctx) {
  if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
  const origin = request.headers.get("Origin");
  if (origin && !ALLOWED_ORIGINS.test(origin)) return new Response("Forbidden", { status: 403 });

  const raw = await request.text(); // sendBeacon posts text/plain
  if (raw.length > MAX_BODY) return new Response("Too large", { status: 413 });
  let body;
  try {
    body = JSON.parse(raw);
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }
  if (!EVENT_TYPES.has(body.type)) return new Response("Unknown event type", { status: 400 });

  const ua = request.headers.get("User-Agent") || "";
  const ip = request.headers.get("CF-Connecting-IP") || "";
  const salt = env.IP_HASH_SALT || "";
  const day = new Date().toISOString().slice(0, 10);
  const ipHash = (await sha256Hex(`${salt}|${ip}`)).slice(0, 16);
  const visitorDayId = (await sha256Hex(`${salt}|${ip}|${ua}|${day}`)).slice(0, 16);
  const sessionId = clip(body.session_id, 64);

  if (body.type !== "page_view") {
    await env.DB.prepare(
      "INSERT INTO events (session_id, visitor_day_id, type, label, data) VALUES (?, ?, ?, ?, ?)",
    ).bind(sessionId, visitorDayId, body.type, clip(body.label, 200), clip(body.data ? JSON.stringify(body.data) : null, 2000)).run();
    return new Response(null, { status: 204 });
  }

  const cf = request.cf || {};
  const { browser, os, device } = parseUserAgent(ua);
  const isBot = BOT_UA.test(ua) ? 1 : 0;
  const utm = body.utm || {};
  const seenToday = await env.DB.prepare("SELECT 1 FROM page_views WHERE visitor_day_id = ? LIMIT 1")
    .bind(visitorDayId).first();

  const row = {
    session_id: sessionId, visitor_day_id: visitorDayId, ip_hash: ipHash, is_bot: isBot,
    path: clip(body.path, 300), referrer: clip(body.referrer, 500),
    utm_source: clip(utm.source, 100), utm_medium: clip(utm.medium, 100), utm_campaign: clip(utm.campaign, 100),
    country_code: cf.country || null, country_name: countryName(cf.country), region: cf.region || null,
    city: cf.city || null, postal_code: cf.postalCode || null, continent: cf.continent || null,
    is_eu: cf.isEUCountry === "1" ? 1 : 0, timezone: cf.timezone || null,
    latitude: cf.latitude ? Number(cf.latitude) : null, longitude: cf.longitude ? Number(cf.longitude) : null,
    asn: cf.asn || null, network: cf.asOrganization || null, cf_colo: cf.colo || null,
    user_agent: clip(ua, 500), browser, os, device,
    accept_language: clip(request.headers.get("Accept-Language"), 200), browser_language: clip(body.lang, 35),
    client_timezone: clip(body.tz, 64), screen: clip(body.screen, 20), viewport: clip(body.viewport, 20),
  };
  const columns = Object.keys(row);
  await env.DB.prepare(
    `INSERT INTO page_views (${columns.join(", ")}) VALUES (${columns.map(() => "?").join(", ")})`,
  ).bind(...Object.values(row)).run();

  if (!seenToday && !isBot && env.TELEGRAM_TOKEN) {
    const place = [row.city, row.region, row.country_name].filter(Boolean).join(", ") || "Unknown";
    ctx.waitUntil(sendTelegram(env, [
      "<b>ibryam.com — New Visitor</b>",
      `📍 ${escapeHtml(place)}`,
      `🏢 ${escapeHtml(row.network || "unknown network")}`,
      `🔗 ${escapeHtml(row.referrer || "direct")}`,
      `💻 ${escapeHtml(`${browser} · ${os} · ${device}`)}`,
    ].join("\n")));
  }
  return new Response(null, { status: 204 });
}

// ── Server logs from the HF Space (/api/log) ────────────────────────────────

async function recordServerLog(request, env) {
  if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
  if (!hasServerSecret(request, env)) return new Response("Forbidden", { status: 403 });
  let body;
  try {
    body = await request.json();
  } catch {
    return new Response("Invalid JSON", { status: 400 });
  }

  if (body.kind === "chat_turn") {
    if (typeof body.question !== "string" || !body.question) return new Response("question required", { status: 400 });
    await env.DB.prepare(
      `INSERT INTO chat_turns (session_id, question, answer, category, language, is_unknown, tools,
         latency_ms, model, input_tokens, output_tokens, eval_decision, eval_reason, error)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).bind(
      clip(body.session_id, 64), body.question, body.answer ?? null, clip(body.category, 40), clip(body.language, 10),
      body.is_unknown ? 1 : 0, body.tools ? JSON.stringify(body.tools) : null, body.latency_ms ?? null,
      clip(body.model, 60), body.input_tokens ?? null, body.output_tokens ?? null,
      clip(body.eval_decision, 20), clip(body.eval_reason, 500), clip(body.error, 1000),
    ).run();
    return new Response(null, { status: 204 });
  }

  if (body.kind === "lead") {
    if (typeof body.email !== "string" || !body.email) return new Response("email required", { status: 400 });
    await env.DB.prepare("INSERT INTO leads (session_id, name, email, notes) VALUES (?, ?, ?, ?)")
      .bind(clip(body.session_id, 64), clip(body.name, 200), clip(body.email, 320), clip(body.notes, 4000)).run();
    return new Response(null, { status: 204 });
  }

  return new Response("Unknown kind", { status: 400 });
}

// ── Daily report (cron) ─────────────────────────────────────────────────────

async function sendDailyReport(env) {
  const since = new Date(Date.now() - 24 * 3600 * 1000).toISOString();
  const all = (sql) => env.DB.prepare(sql).bind(since).all().then((r) => r.results);
  const one = (sql) => env.DB.prepare(sql).bind(since).first();

  const views = await one(
    "SELECT COUNT(*) AS views, COUNT(DISTINCT visitor_day_id) AS visitors FROM page_views WHERE ts >= ? AND is_bot = 0",
  );
  const countries = await all(
    "SELECT COALESCE(country_name, 'Unknown') AS k, COUNT(DISTINCT visitor_day_id) AS n FROM page_views WHERE ts >= ? AND is_bot = 0 GROUP BY k ORDER BY n DESC LIMIT 6",
  );
  const networks = await all(
    "SELECT COALESCE(network, 'Unknown') AS k, COUNT(DISTINCT visitor_day_id) AS n FROM page_views WHERE ts >= ? AND is_bot = 0 GROUP BY k ORDER BY n DESC LIMIT 6",
  );
  const referrers = await all(
    "SELECT COALESCE(NULLIF(referrer, ''), 'direct') AS k, COUNT(*) AS n FROM page_views WHERE ts >= ? AND is_bot = 0 GROUP BY k ORDER BY n DESC LIMIT 5",
  );
  const clicks = await all(
    "SELECT COALESCE(label, type) AS k, COUNT(*) AS n FROM events WHERE ts >= ? AND type IN ('click', 'chat_open') GROUP BY k ORDER BY n DESC",
  );
  const chat = await one(
    "SELECT COUNT(*) AS turns, COUNT(DISTINCT session_id) AS conversations, COALESCE(SUM(input_tokens), 0) AS tin, COALESCE(SUM(output_tokens), 0) AS tout FROM chat_turns WHERE ts >= ?",
  );
  const categories = await all(
    "SELECT COALESCE(category, 'uncategorised') AS k, COUNT(*) AS n FROM chat_turns WHERE ts >= ? GROUP BY k ORDER BY n DESC",
  );
  const unknowns = await all("SELECT question AS k FROM chat_turns WHERE ts >= ? AND is_unknown = 1 ORDER BY ts DESC LIMIT 5");
  const leads = await all("SELECT name, email FROM leads WHERE ts >= ? ORDER BY ts DESC");

  const list = (rows, fmt = (r) => `${r.k}: ${r.n}`) =>
    rows.length ? rows.map((r) => `  • ${escapeHtml(fmt(r))}`).join("\n") : "  none";

  const text = [
    "<b>ibryam.com — Daily Report</b> (last 24h)",
    `👀 Visitors: ${views.visitors} · page views: ${views.views}`,
    `Countries:\n${list(countries)}`,
    `Networks / companies:\n${list(networks)}`,
    `Referrers:\n${list(referrers)}`,
    `Clicks:\n${list(clicks)}`,
    `💬 Chat: ${chat.conversations} conversations · ${chat.turns} questions · ${chat.tin + chat.tout} tokens`,
    `By category:\n${list(categories)}`,
    `❓ Unknown questions:\n${list(unknowns, (r) => r.k.slice(0, 120))}`,
    `📧 New leads:\n${list(leads, (r) => `${r.name || "?"} — ${r.email}`)}`,
  ].join("\n\n");

  await sendTelegram(env, text.slice(0, 4096));
}
