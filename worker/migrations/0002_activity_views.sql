-- Ready-made activity views. Every view joins the visitor's first page view of the
-- session for location/network context. Filter bots with `WHERE is_bot = 0`.

CREATE VIEW v_visits AS
SELECT ts, session_id, visitor_day_id, is_bot, path, referrer, utm_source, utm_medium, utm_campaign,
       country_name, region, city, network, timezone, browser, os, device, browser_language, screen, viewport
FROM page_views;

CREATE VIEW v_events AS
SELECT e.ts, e.session_id, e.type, e.label, e.data,
       pv.country_name, pv.city, pv.network, pv.referrer, pv.device, pv.is_bot
FROM events e
LEFT JOIN page_views pv ON pv.id = (SELECT MIN(p.id) FROM page_views p WHERE p.session_id = e.session_id);

CREATE VIEW v_clicks AS
SELECT ts, session_id, CASE WHEN type = 'chat_open' THEN 'chat_open' ELSE label END AS clicked,
       country_name, city, network, referrer, device, is_bot
FROM v_events
WHERE type IN ('click', 'chat_open');

CREATE VIEW v_engagement AS
SELECT ts, session_id,
       json_extract(data, '$.seconds')    AS seconds_on_page,
       json_extract(data, '$.max_scroll') AS max_scroll_pct,
       json_extract(data, '$.sections')   AS sections_seen,
       country_name, city, network, device, is_bot
FROM v_events
WHERE type = 'engagement';

CREATE VIEW v_questions AS
SELECT t.ts, t.session_id, t.question, t.answer, t.category, t.language, t.is_unknown, t.tools,
       t.latency_ms, t.model, t.input_tokens, t.output_tokens, t.eval_decision, t.eval_reason, t.error,
       pv.country_name, pv.city, pv.network, pv.referrer, pv.device
FROM chat_turns t
LEFT JOIN page_views pv ON pv.id = (SELECT MIN(p.id) FROM page_views p WHERE p.session_id = t.session_id);

CREATE VIEW v_unknown_questions AS
SELECT ts, question, answer, category, language, country_name, city, network
FROM v_questions
WHERE is_unknown = 1;

CREATE VIEW v_leads AS
SELECT l.ts, l.name, l.email, l.notes,
       pv.country_name, pv.city, pv.network, pv.referrer,
       (SELECT COUNT(*) FROM chat_turns t WHERE t.session_id = l.session_id) AS questions_asked,
       (SELECT group_concat(t.question, ' | ') FROM chat_turns t WHERE t.session_id = l.session_id) AS questions
FROM leads l
LEFT JOIN page_views pv ON pv.id = (SELECT MIN(p.id) FROM page_views p WHERE p.session_id = l.session_id);

CREATE VIEW v_daily_summary AS
WITH days AS (
  SELECT substr(ts, 1, 10) AS day FROM page_views UNION SELECT substr(ts, 1, 10) FROM events
  UNION SELECT substr(ts, 1, 10) FROM chat_turns UNION SELECT substr(ts, 1, 10) FROM leads
)
SELECT day,
  (SELECT COUNT(DISTINCT visitor_day_id) FROM page_views WHERE substr(ts, 1, 10) = day AND is_bot = 0) AS visitors,
  (SELECT COUNT(*) FROM page_views WHERE substr(ts, 1, 10) = day AND is_bot = 0) AS page_views,
  (SELECT COUNT(*) FROM events WHERE substr(ts, 1, 10) = day AND label = 'cv_download') AS cv_downloads,
  (SELECT COUNT(*) FROM events WHERE substr(ts, 1, 10) = day AND type = 'chat_open') AS chat_opens,
  (SELECT COUNT(*) FROM chat_turns WHERE substr(ts, 1, 10) = day) AS questions,
  (SELECT COUNT(*) FROM chat_turns WHERE substr(ts, 1, 10) = day AND is_unknown = 1) AS unknown_questions,
  (SELECT COUNT(*) FROM leads WHERE substr(ts, 1, 10) = day) AS leads,
  (SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM chat_turns WHERE substr(ts, 1, 10) = day) AS tokens
FROM days;

CREATE VIEW v_questions_by_category AS
SELECT COALESCE(category, 'uncategorised') AS category, COUNT(*) AS questions, SUM(is_unknown) AS unknown,
       COUNT(DISTINCT session_id) AS sessions, MAX(ts) AS last_asked
FROM chat_turns
GROUP BY 1;

CREATE VIEW v_visitors_by_country AS
SELECT COALESCE(country_name, 'Unknown') AS country, COUNT(DISTINCT visitor_day_id) AS visitors,
       COUNT(*) AS page_views, MAX(ts) AS last_visit
FROM page_views
WHERE is_bot = 0
GROUP BY 1;

CREATE VIEW v_visitors_by_network AS
SELECT COALESCE(network, 'Unknown') AS network, country_name, COUNT(DISTINCT visitor_day_id) AS visitors,
       COUNT(*) AS page_views, MAX(ts) AS last_visit
FROM page_views
WHERE is_bot = 0
GROUP BY 1, 2;

CREATE VIEW v_referrers AS
SELECT COALESCE(NULLIF(referrer, ''), 'direct') AS referrer, utm_source, COUNT(DISTINCT visitor_day_id) AS visitors,
       COUNT(*) AS page_views, MAX(ts) AS last_visit
FROM page_views
WHERE is_bot = 0
GROUP BY 1, 2;
