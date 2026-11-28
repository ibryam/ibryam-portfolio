# Lessons

Patterns learned from corrections in this project. Updated after every user correction.
Reviewed at the start of each session.

---

<!-- Format:
## [Short rule title]
**Rule:** What to do (or not do).
**Why:** The reason — often a past incident or the user's strong preference.
**How to apply:** When this kicks in; edge cases where the rule bends.
-->

- [2026-11-28] MISTAKE: wrote the salary figure into tasks/roadmap.md while noting it must stay out of the public repo, and pushed it (3131e48) → RULE: IF text contains salary, phone-only-on-request data, client names or anything marked private THEN never write it into any tracked file (code, docs, tasks, commit messages); refer to it by name only (e.g. "the SALARY_EXPECTATIONS secret"); before every push run `git diff --cached | grep -iE "chf|eur|salary|[0-9]{2,3}k"` and inspect hits.
