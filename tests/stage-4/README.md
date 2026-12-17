# Examiner suite: Exposure stage 4

These are independent black-box tests, written from `spec/stage-4.md`, the stage-1 to stage-3 specs and `ledger/stage-4.md` @ b1ed61e. They were committed (40a2999) before any stage-4 product code, `test/stage_4/test_sample.py` or `world_4.py` was opened. `world_4.py` was read afterwards, and only to drive `score4.py`.

| File | What |
|---|---|
| `suite4.py` | 24 stage-4 tests tagged R301–R331 and D9–D14. `--stage3-tests`, `--stage2-tests` and `--stage1-tests` run the earlier suites against the stage-4 service. Before those comparisons, `NormClient4` removes the null fields stage 4 adds (`amended_day`, `withdrawn_day`, `accepted_until`). For the stage-1 and stage-2 runs it also removes the stage-3 fields. |
| `model4.py` | The reference model. It keeps the log of accepted requests and replays it by moment (day, then acceptance order) for every read: "now", `as_of`, and `known` prefixes cut at the first 200/201 request with a later day. It reuses model3 for rules 3 and 4 and the starting policy on the "now" state, leaving out exposures accepted on the plan's day. |
| `score4.py` | Plays `world_4.make_quarter(seed, profile=p)` for all four profiles, then runs `world_4.audit`. It does this for a POLICY=baseline build and one or more candidate builds, and prints each loss and `held.quarter_score`. |

## Run

```sh
PY=/data/darkfactory/run1/starfield-buildathon-2026/.venv/bin/python
$PY tests/stage-4/suite4.py --url http://127.0.0.1:PORT --stage1-tests --stage2-tests --stage3-tests \
    --restart-cmd "docker kill -s KILL <ctr> && docker start <ctr>" \
    --stage3-url URL3 --stage2-url URL2 --stage1-url URL1 --baseline-url URLB
python3 tests/stage-4/suite4.py --list                     # coverage by ledger number
$PY tests/stage-4/score4.py --baseline URLB --url URL --seed 1
```

The options supply the following:

| Option | Service | Needed by |
|---|---|---|
| `--stage3-url` | stage-3/ cf5c857 | R327, R328 |
| `--stage2-url` | stage-2/ b0f0b12 | D11 |
| `--stage1-url` | stage-1/ 09a4835 | D11 |
| `--baseline-url` | stage-4/ started with `POLICY=baseline` | R330 |
| `--restart-cmd` | a command that SIGKILLs and restarts the service | R328 floors after a restart |

A test whose service or command is missing is reported as SKIP, never as PASS.

## Tests not run against stage 4, and why

- Two stage-1 tests are left out: `stale_time_every_endpoint` and `check_order`. Each sends a scan dated one day before the highest day and expects `409 stale_time`. S4 "Late scans" says: "A scan's `day` may be up to 14 lower than the highest accepted `day`." `late_scan_window` checks the new rule: 14 days back is accepted, 15 is refused, and every other request still keeps §3's rule.
- The stage-3 R223 baseline comparison is skipped in the stage-3 run because it needs a stage-3 baseline build. Stage 4 replaces that baseline with R330, which `baseline_policy_matches_model` checks, with acceptances included.

## Coverage by ledger number

| Ledger | Tests |
|---|---|
| R301 | amendment_withdrawal_validation_auth_order (16 invalid bodies, versions checked in the advisory's ecosystem), amendments_move_exposures_and_fix_by, random walk |
| R302 | withdrawal_closes_and_stays_closed, random walk |
| R303–R305 | amendment_withdrawal_validation_auth_order (auth, 404 before 422, Idempotency-Key, stale_time, replay, record fields), import_stage3_export (old bodies) |
| R306, R307, D9 | late_exploit_since (since validation, before_publication, D9 order, past days and known) |
| R308–R313 | late_scan_moves_opening_earlier_and_splits (earlier opening, split, same-day close/reopen, same-day acceptance order), amendments_move_exposures_and_fix_by, withdrawal_closes_and_stays_closed, random walk |
| R314–R317 | late_scan_window, known_equals_what_was_read_then, random walk |
| R318, D10 | known_validation |
| R319, D12 | known_equals_what_was_read_then (captured reads compared with later `known` reads), known_prefix_cut_by_first_success_not_refusals, random walk |
| R320, R321 | acceptance_validation_auth_order |
| R322–R324 | accepted_exposures_weigh_zero (overlapping acceptances, highest until, counts kept, risk 0), acceptance_covers_reopened_exposure_in_span, random walk |
| R325 | rule4_ignores_accepted_exposures, random walk (model rule-4 check excludes accepted pairs) |
| R326 | failed_upgrade_is_proposed_again, random walk (about 20% of planned upgrades are not carried out) |
| R327, R328 | import_stage3_export (exact replay, scan and known floors, no new as_of floor, floors survive stage-4 export/import and SIGKILL) |
| R329 | stage4_roundtrip |
| R330 | baseline_policy_matches_model (plans of a POLICY=baseline build compared with model4's policy, acceptances included) |
| R331 | late_scans_and_known_reads_at_full_volume (500 late scans, amendments, 50 concurrent as_of/known reads, plan with 1000 slots; twice: late scans and 80 criticality changes on day 180, then 50 concurrent summaries for 50 different past days, each under 1 s; with `--restart-cmd`, then SIGKILL at full volume: healthy within 60 s (R11), same answers, reads after restart under 1 s, export/import/reset under 10 s), score4.py |
| D14 | late_scans_and_known_reads_at_full_volume: every 50-concurrent late-quarter read burst under 0.8 s (writes under 1 s, R331); healthy within 60 s after SIGKILL with the full-quarter WAL |
| R313/R319 caching | warm_history_corrected_by_every_mutation_kind (every as_of and several known days re-read after each of 13 writes of every kind) |
| D11 | import_stage2_export_floors, import_stage1_export_floors |
| D13 | sigkill_keeps_every_stage4_answer (needs `--restart-cmd` that SIGKILLs: 40 concurrent acceptances, an amendment, a withdrawal, a late scan, an exploit with since and a final write acknowledged just before the kill; after restart, the model matches now/as_of/known and every key replays its first answer); stage-1 sigkill_restart_keeps_every_answer via `--stage1-tests` |
