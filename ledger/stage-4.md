# Stage 4 requirement ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-4.md` (read in full by the lead).
Folder: `stage-4/`, started as a copy of the closed `stage-3/` at cf5c857 (no `.git` inside). `stage-1/`, `stage-2/`, `stage-3/` are frozen.
Stage material: `challenges/exposure/test/world_4.py` (`PROFILES = standard, shared, staggered, interrupted`), `test/stage_4/test_sample.py`, `test/held.py`.
`S4` = stage-4 spec; `§n` = stage-1 section; named sections = stage-2/3. Ledgers stage-1 (R1–R78), stage-2 (R101–R141), stage-3 (R201–R224) still apply except where restated below. stage-4/ is graded against suites 1–4.

## A. Amendments and withdrawals
- R301. `POST /advisories/{id}/amendments` (feed) `{day, ranges?, severity?}` with at least one of `ranges`/`severity`, each validated as §7 (1–10 ranges in the advisory's ecosystem, introduced < fixed; severity int 0–100); else 422. → `200 {"advisory": {...}}`. From then on the advisory has the new values.
- R302. `POST /advisories/{id}/withdrawal` (feed) `{day}` only → `200 {"advisory": {...}}`. From then on the advisory exposes nothing (its open exposures close at that moment; later scans do not reopen them).
- R303. Both require `Idempotency-Key` (§12); both carry `day` with normal stale_time rules; unknown advisory id → 404; other callers → 403.
- R304. Amending, withdrawing, or flagging exploited (§7) a withdrawn advisory → `409 withdrawn`.
- R305. Advisory record shows current `ranges` and `severity`, and always carries `amended_day` (day of last amendment or null) and `withdrawn_day` (or null), plus all earlier fields (published_day, exploited_day, ecosystem…). Exception (R327): replay of a response completed before an imported export repeats the old body exactly.

## B. Exploits found late
- R306. `POST /advisories/{id}/exploited` may carry `since`: integer 0 ≤ since ≤ flag's `day`; anything else → 422. `since` < advisory's `published_day` → `409 before_publication`. exploited_day = since, else the flag's day.
- R307. A late `exploited_day` applies to weights and `exploited` on every day ≥ it, including past days read with `as_of`.

## C. Exposures over time (restated rule 2, §9, rule 5)
- R308. Requests are ordered by `day`, then by the order the service accepted them (a "moment").
- R309. A deployment runs, at a moment, what its last scan up to that moment reported.
- R310. An advisory has, at a moment, the ranges and severity in force after its amendments up to that moment, else those it was published with — partial amendments accumulate (a ranges-only amendment keeps an earlier severity change, and vice versa); it covers nothing before its publication or after its withdrawal.
- R311. An exposure runs from the moment rule 2 starts to hold until the moment it stops; `opened_day` = day of its first moment (late scans can move it earlier or split history).
- R312. Rule 5 replaced: `fix_by` = opened_day + days per §9 for the advisory's severity **on the day read** (highest accepted day, or `as_of`); an amendment of severity moves fix_by (and thus `overdue`).
- R313. An open exposure is one that holds now. "Reading the past" shows each day as known now, including what later-arriving late scans say about it.

## D. Late scans
- R314. A scan's `day` may be up to 14 lower than the highest accepted day; lower → `409 stale_time`. Every other request keeps §3's rule (any lower day → stale_time).
- R315. A late scan changes what the deployment runs only until that deployment's next later scan (by moment order). It does not raise or lower the highest accepted day.
- R316. `last_scan_day` = the highest `day` among the deployment's scans (with `as_of`: among scans with day ≤ as_of).
- R317. Idempotent replay of a scan still precedes the stale_time check (§12).

## E. Reading what was known
- R318. `GET /exposures` and `GET /summary` accept `known` together with `as_of`: integer day with as_of ≤ known ≤ highest accepted day. Anything else, or `known` without `as_of` → 422, checked after `as_of`.
- R319. With `known`, the response shows day `as_of` as the service knew it at the end of day `known`: as if the only requests made were those accepted before the first accepted request with `day` > known (an acceptance-order prefix of the log; "accepted" = answered 200/201 — refusals do not cut the prefix, and late scans with day ≤ known accepted before that cut are included).

## F. Accepted risk
- R320. `POST /acceptances` (team for own deployments, ops) `{deployment_id, advisory_id, until, day}` → `201 {"acceptance": {"deployment_id","advisory_id","from": <day>,"until"}}`. `until` integer ≥ day else 422. Idempotency-Key required (§12); stale_time applies; feed/scanner → 403.
- R321. Unknown deployment, or another team's to a team → `404 not_found`. Advisory to which the deployment has no open exposure now (incl. unknown or withdrawn advisory) → `409 not_exposed`.
- R322. An exposure is accepted on day d when an acceptance of its (deployment, advisory) has from ≤ d ≤ until (applies to any exposure of that pair in that span).
- R323. Every exposure record carries `accepted_until`: the highest `until` among acceptances covering the day read (now, or as_of), else null.
- R324. On a day it is accepted, an exposure is not `overdue` and its weight (§11) is 0 (summary `overdue` and `risk` reflect this; `open_exposures` and `exploited_open` still count it).
- R325. Rule 4 does not count an exposure accepted on the plan's day (a plan need not close it; it may still choose to).

## G. Failed upgrades
- R326. A team may fail to carry out a planned upgrade: the deployment runs what it ran before and the scanner reports only actual changes. The service never assumes a planned upgrade happened; later plans may propose it again.

## H. State takeover
- R327. `POST /_test/import` also accepts a document exported by the stage-3 service (stage-3/ at cf5c857): advisories never amended or withdrawn, no acceptances, quarter continues, pre-export responses replayed exactly (old bodies, without new fields).
- R328. After such an import, a scan dated before the highest day the document records → `409 stale_time` (the 14-day late window cannot reach before it), and `known` must also be ≥ that day, earlier → 422. An existing `as_of` floor from an earlier import (R221) persists, but a stage-3 document creates no new `as_of` floor: its own history stays readable with `as_of` (e.g. prior floor 2, export day 5: `as_of=2&known=5` allowed, `known=4` → 422, new scan day 4 → 409 stale_time). Idempotent replay still precedes stale_time. Floors survive restart and a later stage-4 export/import.
- R329. Stage-4 export/import round-trips amendments, withdrawals, late flags, late scans with their acceptance order, and acceptances; foreign document → 422.

## I. Starting policy and goal
- R330. Baseline: the stage-3 policy (R223) with every open exposure accepted on the plan's day left off the list.
- R331. Goal: lower loss than R330 on `world_4` quarters of every profile incl. `interrupted` (failed upgrades), audits passing, every request < 1 s (reset/import < 10 s) — including `as_of`/`known` reads and plans after late scans at full volume.

## Lead decisions on open points
- D9. State-check order on `/exploited`: `409 withdrawn` → `409 already_exploited` → `409 before_publication` (advisory state before the value's relation to it). `since` range errors are body 422s.
- D10. `GET /deployments/{id}` does not take `known` (S4 names only exposures and summary); it treats a `known` parameter exactly as it treats any other unrecognised query parameter in stages 1–3 (unchanged behaviour).
- D11. Stage-1 and stage-2 documents imported into stage 4 get the same treatment as a stage-3 document (no amendments/acceptances, same scan and `known` floor at the document's highest day).
- D12. `accepted_until` with `known`: acceptances accepted in the known prefix only (R319 applies to every request kind).
- D13. Durability (R13, spec §2): the spec requires state to survive a restart of the container, including one that gives the process no chance to shut down (SIGKILL); it does not name host power loss or kernel crash. SQLite WAL with `synchronous=NORMAL` meets this: per the SQLite documentation (pragma synchronous; WAL), a WAL commit at NORMAL may roll back only after a power loss or operating-system crash, not after an application crash, because committed frames sit in the WAL file in the kernel page cache. Accepted on condition the gate's SIGKILL check (container killed under load) shows every acknowledged response intact after restart. Evidence for the change: server-side SQLite save stalls of 2,095.64 ms and 1,221.77 ms with about 2 ms CPU each (builder profile, seed 168 requests 25871 and 25879).
- D14. WAL growth (R12/R13 with spec §2 limits): checkpointing only before reset/import replaces the journal is accepted with no cap on WAL size. A quarter's volume is bounded by spec §2 (180 days, stated entity limits), and reset/import truncate the WAL. Observed: 216 MB in the largest quarter measured (builder, a48bc8f). Growth beyond one quarter's volume without a reset is an open risk, not a requirement. Conditions: start to first healthy response after SIGKILL with a full-quarter WAL stays under 60 s, and late-quarter reads at 50 concurrent stay under 0.8 s.
