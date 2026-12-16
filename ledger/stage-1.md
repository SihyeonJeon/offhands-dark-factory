# Stage 1 requirement ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` (read in full by the lead).
Folder: `stage-1/`. Simulator for this stage: `challenges/exposure/test/world_1.py`; score: `test/held.py`.
Each line is one testable requirement. `S§n` = spec section. Status column is filled by the lead from gate verdicts.

## A. Global rules (S§1)
- R1. What a deployment runs is exactly what its latest scan reported; nothing else (plans, changes) alters it.
- R2. A deployment is exposed to an advisory exactly while it runs the advisory's package at a version inside one of its ranges.
- R3. A plan upgrades only deployments whose windows include the plan's day, only packages the deployment runs, only to a released version newer than the one it runs; at most `slots` upgrades; at most one per (deployment, package).
- R4. A plan has fewer than `slots` upgrades only when no further R3-allowed upgrade would close an open exposure.
- R5. An exposure's fix-by day is set when it opens and never changes (not by deployment changes, not by anything).
- R6. R1–R5 hold under concurrent requests and retries.
- R7. Days are integers; all arithmetic exact (no floats in weights/risk).

## B. Delivery (S§2)
- R8. `stage-1/` holds an HTTP service, a `Dockerfile` and a `RUN.md` whose command builds and starts it without manual setup.
- R9. Image started with `-e PORT=<port>`; service listens on that port.
- R10. No outbound network at run time (all deps fetched at build time).
- R11. Limits: 2 vCPU, 3 GiB; first healthy response within 60 s of start; up to 50 requests in flight.
- R12. Data volume up to 20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories, 30 packages/deployment, 180 days — every request still under 1 s (10 s for reset/import).
- R13. Disk kept across container restart; state survives restart including SIGKILL: every response sent stays true afterward (durable before responding).

## C. Days, versions, ranges, names (S§3)
- R14. Every state-changing request (except `/_test/reset` and `/_test/import`) carries `day`, integer ≥ 0; service never uses its own clock. Installed upgrades are never inferred from plans; only scans change what runs.
- R15. `day` lower than highest accepted day → `409 stale_time`, changing nothing. Equal day is allowed.
- R16. Highest accepted day rises only with a `200`/`201` response.
- R17. Day d is in windows when `d mod 7` ∈ windows.
- R18. Version = `MAJOR.MINOR.PATCH`, three non-negative ints, ≤ 9 digits each, no leading zero (`0` allowed), nothing else (no whitespace, `v`, suffix). Otherwise `422 validation_failed`.
- R19. Versions compare numerically component by component (`1.10.0` > `1.9.0`).
- R20. Range `{"introduced": v|null, "fixed": v|null}`; v inside when (introduced null or v ≥ introduced) and (fixed null or v < fixed).
- R21. When both bounds set, introduced < fixed; otherwise `422`.
- R22. Package name `^[a-z0-9][a-z0-9-]{0,63}$`; ids (team_id, deployment_id, advisory_id) `^[A-Za-z0-9_.:-]{1,64}$`; else `422`.
- R23. Names/ids order by plain string comparison (codepoint), not locale/natural.

## D. Runtime contract (S§4)
- R24. `GET /health` → 200 once ready (no auth).
- R25. Error body `{"error": {"code": ..., "message": ...}}` with the stated status.
- R26. Malformed body / missing field / wrong type / out-of-range → `422 validation_failed` (booleans are not integers; floats are not integers).
- R27. Unknown field in body or in any nested object → `422 validation_failed`.
- R28. Unknown id in path → `404 not_found`.
- R29. Check order, first failure wins: token(401) → permission(403) → path ids(404) → body(422) → repeated idempotency key (S§12) → stale_time(409) → state the request needs (404 body-referenced team, 409 conflicts…).
- R30. `POST /_test/reset` replaces all state with body {teams[{team_id,token}], deployments[{deployment_id,team_id,criticality,windows}], feed_token, scanner_token, ops_token} → 204. Invalid body → 422, changes nothing.
- R31. Reset validation: ids and tokens unique non-empty strings (tokens unique across all callers); criticality int 1–5; windows non-empty list of distinct ints 0–6; deployment team_id must be listed.
- R32. After reset: highest accepted day 0; no releases, advisories, scans, plans; idempotency records cleared.

## E. Callers & tokens (S§5)
- R33. All endpoints except `/health` and `/_test/*` require `Authorization: Bearer <token>`; missing/unknown → `401 unauthenticated`; known but not allowed → `403 forbidden`.
- R34. Permissions: feed = releases, advisories, exploited; scanner = scans; team = read own deployments & their exposures; ops = plans, changes, tokens, read all deployments/exposures/advisories/summary.
- R35. Another team's deployment is `404 not_found` to a team (not 403).
- R36. `POST /tokens` (ops) body: `token`, `day`, and exactly one of `role` (value `"feed"` or `"scanner"`) or `team_id`. Anything else → 422. → `200 {"token": {"team_id": "t1", "day": 12}}` (or `{"token": {"role": ..., "day": ...}}`); response never repeats the token.
- R37. Unknown team in `/tokens` → `404 not_found`.
- R38. A token any caller holds or has ever held → `409 token_taken`.
- R39. After rotation the old token is unknown (401) and the new one acts as that caller.

## F. Releases (S§6)
- R40. `POST /releases` (feed) {package, version, day} → `201 {"release": {"package","version","day"}}`. Package exists once it has a release.
- R41. Same package+version again → `409 already_released`.

## G. Advisories (S§7)
- R42. `POST /advisories` (feed): advisory_id, package, ranges (1–10), severity int 0–100, likelihood int 0–1000, day. Package need not be released. → 201 `{"advisory": {...}}` with all given fields, `published_day` = day (no `day` key), `exploited_day` null. Same full wrapper for R45/R46.
- R43. Known advisory_id → `409 already_exists`.
- R44. Publishing opens exposures immediately for deployments currently running an affected version (opened_day = publish day).
- R45. `POST /advisories/{id}/exploited` (feed) {day} → 200 with exploited_day set; already flagged → `409 already_exploited`; unknown id → 404.
- R46. `GET /advisories/{id}` (ops) → `{"advisory": {...}}`; unknown → 404.

## H. Deployments & scans (S§8)
- R47. `POST /deployments/{id}/scans` (scanner) {day, packages[{package,version}]} → `200 {"deployment": {...}}`; list replaces everything; empty list = runs nothing.
- R48. Package listed twice in a scan → 422.
- R49. Package+version not released → `409 unknown_release` (state check, after stale_time).
- R50. `GET /deployments/{id}` (team own, ops) → `{"deployment": {...}}`: deployment_id, team_id, criticality, windows, packages (sorted by package), last_scan_day (null before first scan; equals the latest scan's day even for an empty scan). Values current as of the highest accepted day.
- R51. `POST /deployments/{id}/changes` (ops) {day, criticality?, windows?}; at least one of the two, each validated as in R31 → 200 `{"deployment": ...}`.
- R52. From the change's day on, record, weights and later plans use the new values.
- R53. A change never moves an open exposure's fix_by.

## I. Exposures (S§9)
- R54. Exposure opens on the day R2 starts to hold (via scan or via publication) and closes the day it stops; reopening is a new exposure with a new opened_day/fix_by.
- R55. Record: deployment_id, advisory_id, package, version (currently run), opened_day, fix_by, exploited, overdue.
- R56. fix_by = opened_day + 7 (sev ≥ 90), +30 (70–89), +90 (40–69), +180 (< 40).
- R57. exploited true once advisory has exploited_day; overdue true when highest accepted day > fix_by.
- R58. `GET /exposures` → `{"exposures": [...], "has_more": bool}` open only, ordered by deployment_id then advisory_id; team sees only own; ops all.
- R59. Query `deployment_id` filter (unknown or other team's → 404); `limit` 1–500 default 100; `after` = `<deployment_id>/<advisory_id>` continues strictly after it. Bad limit / malformed after → 422.
- R60. One exposure per (deployment, advisory) at a time, even across overlapping ranges. A scan that changes the version but stays exposed (same range, or a direct move between disjoint affected ranges) keeps the same exposure (same opened_day/fix_by) with updated `version`. (lead reading of R2/R54)

## J. Plans (S§10)
- R61. `POST /plans` (ops) {day, slots 0–1000} → `201 {"plan": {"day","slots","upgrades":[{deployment_id,package,version}]}}`, following R3/R4.
- R62. One plan per day; second → `409 already_planned`.
- R63. An upgrade closes an exposure when the advisory's ranges do not contain the upgrade version.
- R64. A plan changes nothing a deployment runs.

## K. Risk & summary (S§11)
- R65. weight(d) = criticality(on d) × severity × (10 if exploited_day ≤ d else 1) × (5 if d > fix_by else 1).
- R66. `GET /summary` (ops) → {day (highest accepted), open_exposures, overdue, exploited_open, risk}: fleet-wide counts; exploited_open = open exposures with exploited true; risk = sum of open exposures' weights on that day; zeros when empty.
- R67. Loss = Σ over quarter days of weights of exposures that hold after that day's plan is carried out. Lower is better; starting policy (S§14) is the zero mark.

## L. Idempotency (S§12)
- R68. Required `Idempotency-Key` (1–200 chars) on POST releases, advisories, exploited, scans, changes, tokens, plans; missing/invalid → 422.
- R69. Keys scoped per caller (feed / scanner / ops / each team), survive token rotation.
- R70. Same key + same body (+ same path) → first response replayed exactly (status and body), no side effect — including when the first response was a refusal.
- R71. Same key with different body or different path → `409 idempotency_key_reuse`.
- R72. Repeat recognised before stale_time (after token/permission/path/body checks per R29).
- R73. Idempotency records survive restart.

## M. State transfer (S§13)
- R74. `GET /_test/export` → JSON with all state (reset data, releases, advisories, scans, changes, tokens incl. history, exposures, plans, highest day, idempotency responses).
- R75. `POST /_test/import` → 204; afterwards behaves exactly as the exporter would.
- R76. Import of a document the service did not produce → 422, changes nothing.

## N. Plan quality (S§14, scored)
- R77. Scoring goal, not a contract rule (S§14 "a starting point, not a requirement"): lower quarter loss than the starting policy on `world_1.py` quarters (`held.quarter_score`; a tie or worse scores 0). Reference policy for comparisons: weight desc, ties deployment_id asc then advisory_id asc, first upgrade per deployment+package, oldest newer release outside all that advisory's ranges, stop at slots or exhaustion.

## O. Provenance (S§0)
- R78. No source code, API documentation or schemas from existing products in this domain are used; commit messages name references consulted.

## Lead decisions on open points
- D1. `/tokens` body reads as exactly one of `role` ∈ {"feed","scanner"} or `team_id` (consistent with world_1.py's rotation call).
- D2. `windows` are returned in the order last given (the simulator always sends them ascending); examiner tests an unsorted input like [5,1] separately.
