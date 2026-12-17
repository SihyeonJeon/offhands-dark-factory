# Stage 3 requirement ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-3.md` (read in full by the lead).
Folder: `stage-3/`, started as a copy of the closed `stage-2/` at b0f0b12 (no `.git` inside). `stage-1/` and `stage-2/` are frozen.
Stage material: `challenges/exposure/test/world_3.py` (`PROFILES = standard, shared, staggered`; `make_quarter(seed, profile)`), `test/stage_3/test_sample.py`, `test/held.py`.
`S3` = stage-3 spec; `§n` = stage-1 section; named sections ("Versions", "Plans") = stage-2. Ledgers `stage-1.md` (R1–R78) and `stage-2.md` (R101–R141) still apply in full except where replaced below. stage-3/ is graded against suites 1, 2 and 3; the dashboard (R130–R138) must keep working.

## A. Requirements on releases
- R201. `POST /releases` accepts optional `requires`: list of 0–10 entries `{"package": <name>, "range": {"introduced": v|null, "fixed": v|null}}`; each names a package of the **same ecosystem** as the release (no ecosystem field inside the entry; any unknown field → 422).
- R202. A requirement's range follows §3/R20–R21 in the ecosystem's version order ("Versions"; bad version text → 422; both set → introduced strictly older than fixed).
- R203. A requirement names a package other than the release's own, and each package at most once per release; else 422. The named package need not have a release yet.
- R204. The release record always shows `requires` (`[]` when none), entries as given (version text as written, R110). Exception (R220): a replay of a response completed before an imported export repeats that old body exactly, without `requires`.
- R205. On a deployment, package P **requires** package Q when the release of the version of P the deployment runs (same version, R109) lists Q. The requirement **holds** when the deployment runs Q at a version inside the requirement's range (not running Q → does not hold).

## B. Top-level packages and `via`
- R206. A package a deployment runs is **top-level** when no other package the deployment runs requires it (R205; only requirements naming packages the deployment runs count, whether or not they hold).
- R207. Every exposure record gains `via`: the top-level packages from which the exposure's package can be reached by following requires-edges between packages the deployment runs, including the package itself when top-level; package names only, sorted by name, no repeats; `[]` when no top-level package reaches it (e.g. a cycle).
- R208. `via` reflects the deployment's current packages (recomputed on each scan); with `as_of`, the `via` it had then (R215).

## C. Plans (rules 3 and 4 replaced/extended)
- R209. Rule 3 adds: after a deployment's upgrades in a plan are carried out together, every requirement **of** an upgraded package (its new release's `requires`) holds, and every requirement **on** an upgraded package (by other packages the deployment runs after the upgrades) holds. Existing broken requirements not involving an upgraded package do not block.
- R210. Rule 4 replaced: a plan takes fewer than `slots` slots only when no set of upgrades of one deployment, which rule 3 allows to be added to the plan together, would close an open exposure. (Multi-package moves must be found, e.g. S3 example: api 2.0.0 + worker 2.0.0 + libz 1.1.0 together.)
- R211. A deployment's upgrades on one day are carried out at the same time (requirements are checked on the joint result).
- R212. All earlier rule-3 constraints remain: windows, not frozen, packages run, released not yanked versions newer than run, ≤ 1 upgrade per deployment and package, slot counting per "Plans" (shared non-plain slots).

## D. Reading the past (`as_of`)
- R213. `GET /exposures`, `GET /summary` and `GET /deployments/{id}` accept `as_of`: integer day from 0 to the highest accepted `day`; anything else (negative, > highest, non-integer, empty) → 422. On `/exposures` it is checked after `limit` and `after`.
- R214. With `as_of`, responses show the fleet at the end of that day: after every request whose `day` ≤ `as_of`, nothing later.
- R215. Exposures with `as_of`: those open at the end of that day, with the `version` and `via` they had then; `exploited` = advisory's exploited_day ≤ as_of; `overdue` = as_of > fix_by; `opened_day`/`fix_by` as set when opened. All other query params (deployment_id, ecosystem, limit, after, team scoping) apply as without `as_of`.
- R216. Summary with `as_of`: `day` = as_of; counts and `risk` from those exposures with weights on that day (criticality on that day, exploited_day ≤ as_of, as_of > fix_by).
- R217. Deployment with `as_of`: criticality and windows it had then, packages from its latest scan up to that day, that scan's day as `last_scan_day` (null if none).
- R218. Permissions unchanged: a team may use `as_of` on its own deployments/exposures; summary is ops only.
- R219. Every `as_of` read stays under 1 s at full data volume (R12: 180 days, 300 deployments, 30 packages each, 600 advisories), with up to 50 concurrent.

## E. State takeover
- R220. `POST /_test/import` also accepts a document exported by the stage-2 service (stage-2/ at b0f0b12): its releases require nothing, every package keeps its ecosystem, the quarter continues; a response completed before the export is replayed exactly as it was.
- R221. After such an import, `as_of` must also be at least the highest `day` the document records — read as its highest accepted day (R16), not future freeze bounds or refused requests' days; earlier → 422. This floor persists across restart and across a later stage-3 export/import.
- R222. Stage-3 export/import round-trips everything including `requires` and full history needed for `as_of`; foreign documents → 422, nothing changes.

## F. Starting policy (scored zero mark) and goal
- R223. Baseline: §14 with ecosystems, slots, freezes and yanks as in stage 2; an upgrade is added only when rule 3 allows it; its version is the oldest that closes the exposure and that rule 3 allows; exposures no such version closes are passed over. When a walk adds an upgrade, walk the list again. When a walk adds nothing, take the first exposure on the list that a rule-3-allowed set of upgrades of its deployment would close; add such a set with the fewest upgrades (counted as upgrades added, even when shared slots cost less); walk again. Stop when there is none.
- R224. Goal: lower quarter loss than R223 on `world_3` quarters of every profile in `PROFILES` (`make_quarter(seed, profile)`), audits passing, every request < 1 s (reset/import < 10 s).

## Lead decisions on open points
- D6. Query-parameter validation (422: limit, after, ecosystem, as_of) happens before the `deployment_id` filter lookup (404), following §4's "body before state" order.
- D7. A stage-1 document imported into stage 3 is treated like a stage-2 one (all packages plain, no requires) and the same `as_of` floor (R221) applies.
- D8. A requirement entry that names a package of the release's ecosystem implicitly; an `ecosystem` key inside the entry is an unknown field → 422.
