-- One row per page load. Location/network come from Cloudflare (request.cf);
-- the raw IP is never stored, only a salted hash.
CREATE TABLE page_views (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  ts               TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  session_id       TEXT,
  visitor_day_id   TEXT,
  ip_hash          TEXT,
  is_bot           INTEGER NOT NULL DEFAULT 0,
  path             TEXT,
  referrer         TEXT,
  utm_source       TEXT,
  utm_medium       TEXT,
  utm_campaign     TEXT,
  country_code     TEXT,
  country_name     TEXT,
  region           TEXT,
  city             TEXT,
  postal_code      TEXT,
  continent        TEXT,
  is_eu            INTEGER,
  timezone         TEXT,
  latitude         REAL,
  longitude        REAL,
  asn              INTEGER,
  network          TEXT,
  cf_colo          TEXT,
  user_agent       TEXT,
  browser          TEXT,
  os               TEXT,
  device           TEXT,
  accept_language  TEXT,
  browser_language TEXT,
  client_timezone  TEXT,
  screen           TEXT,
  viewport         TEXT
);
CREATE INDEX idx_page_views_ts ON page_views (ts);
CREATE INDEX idx_page_views_session ON page_views (session_id);
CREATE INDEX idx_page_views_visitor ON page_views (visitor_day_id);

-- Clicks and engagement (time on page, scroll depth, sections seen).
CREATE TABLE events (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  ts             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  session_id     TEXT,
  visitor_day_id TEXT,
  type           TEXT NOT NULL,
  label          TEXT,
  data           TEXT
);
CREATE INDEX idx_events_ts ON events (ts);
CREATE INDEX idx_events_session ON events (session_id);
CREATE INDEX idx_events_type ON events (type);

-- One row per chatbot question/answer, written by the HF Space after evaluation.
CREATE TABLE chat_turns (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  ts            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  session_id    TEXT,
  question      TEXT NOT NULL,
  answer        TEXT,
  category      TEXT,
  language      TEXT,
  is_unknown    INTEGER NOT NULL DEFAULT 0,
  tools         TEXT,
  latency_ms    INTEGER,
  model         TEXT,
  input_tokens  INTEGER,
  output_tokens INTEGER,
  eval_decision TEXT,
  eval_reason   TEXT,
  error         TEXT
);
CREATE INDEX idx_chat_turns_ts ON chat_turns (ts);
CREATE INDEX idx_chat_turns_session ON chat_turns (session_id);
CREATE INDEX idx_chat_turns_category ON chat_turns (category);

CREATE TABLE leads (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  session_id TEXT,
  name       TEXT,
  email      TEXT NOT NULL,
  notes      TEXT
);
CREATE INDEX idx_leads_ts ON leads (ts);
