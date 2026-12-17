# Examiner suite: Exposure stage 3

These are independent black-box tests. They were written from `spec/stage-3.md`, the stage-1 and stage-2 specs, and `ledger/stage-3.md` @ 7a4ebb3. They were committed (cb1bcb1) before any stage-3 product code, `test/stage_3/test_sample.py` or `world_3.py` was opened. `world_3.py` was then read only to drive `score3.py`.

| File | What |
|---|---|
| `suite3.py` | 25 stage-3 tests tagged R201–R223 and D6–D8. `--stage2-tests` runs the 23 stage-2 tests and `--stage1-tests` runs the 60 stage-1 tests, both against the stage-3 service. Before those older comparisons, `NormClient3` removes the fields stage 3 adds: `via` on exposures and `requires: []` on release records. |
| `model3.py` | The reference model. It extends `model2`, the stage-2 model, with requires; via (one reachability search per top-level package, so cycles end); end-of-day snapshots for `as_of`; rule 3 checked on a deployment's joint result; rule 4 checked by searching for the fewest-upgrade set; and the R223 starting policy. |
| `score3.py` | Plays `world_3.make_quarter(seed, profile=p)` for every profile, then runs `world_3.audit`. It does this for a baseline build and one or more candidate builds, and prints each loss and `held.quarter_score`. |

## Run

```sh
PY=/data/darkfactory/run1/starfield-buildathon-2026/.venv/bin/python   # Playwright, for the inherited dashboard tests
# everything: stage 3 + stage 2 + stage 1 tests, SIGKILL restarts, takeover imports, R223 differential
$PY tests/stage-3/suite3.py --url http://127.0.0.1:PORT --stage1-tests --stage2-tests \
    --restart-cmd "docker kill -s KILL <ctr> && docker start <ctr>" \
    --stage2-url http://127.0.0.1:PORT2 --stage1-url http://127.0.0.1:PORT1 \
    --baseline-url http://127.0.0.1:PORTB
$PY tests/stage-3/suite3.py --url URL -k R210 -k as_of --seed 3     # a subset, by name or ledger number
python3 tests/stage-3/suite3.py --list                              # coverage by ledger number
# R224: quarter loss on world_3 quarters of every profile
$PY tests/stage-3/score3.py --baseline http://127.0.0.1:PORTB --url URL --seed 1 --seed 2
```

The options supply the following:

| Option | Service | Needed by |
|---|---|---|
| `--stage2-url` | stage-2/ b0f0b12 | R220 |
| `--stage1-url` | stage-1/ 09a4835 | D7 and the stage-2 R128 test |
| `--baseline-url` | stage-3/ started with `POLICY=baseline` | R223 |
| `--restart-cmd` | a command that SIGKILLs and restarts the service | the restart tests |

A test whose service or command is missing is reported as SKIP, never as PASS. `as_of_reads_at_full_volume` (R219) is slow, about 1 minute; `--skip-slow` leaves it out.

## Coverage by ledger number

| Ledger | Tests |
|---|---|
| R201 | requires_validation, requires_record_shape, concurrent_same_key_release_with_requires |
| R202 | requires_validation (order per ecosystem: heron `1.0`==`1.0.0`, wren pre-release older, foreign spellings) |
| R203 | requires_validation (own package, a package twice, an unreleased package accepted) |
| R204 | requires_record_shape, concurrent_same_key_release_with_requires, import_stage2_export (old bodies replayed without requires) |
| R205 | via_basic_and_s3_shape, via_chains_cycles_unrun_and_broken, via_per_ecosystem_and_same_version, random_walk_stage3_vs_model |
| R206 | via_basic_and_s3_shape, via_chains_cycles_unrun_and_broken |
| R207 | the same as R205 (chains, two roots, cycles reached and unreached, requirements naming packages not run, broken requirements) |
| R208 | via_basic_and_s3_shape, via_recomputed_on_scan_and_kept_in_history |
| R209 | s3_example_three_slots, s3_example_two_slots, rule3_of_and_on_requirements, requirements_checked_on_joint_result, plans_random_with_requirements, random_walk_stage3_vs_model, baseline_policy_matches_model |
| R210 | the S3 example with 3, 2 and 1 slots, plain and wren; shared wren slots across 3 deployments; random worlds checked by the model's fewest-set search |
| R211 | s3_example_three_slots, requirements_checked_on_joint_result |
| R212 | earlier_rule3_limits_still_apply_to_sets (window, freeze, yank) and the random tests |
| R213 | as_of_validation_and_order (13 bad values on 3 endpoints, ceiling, refusals do not raise it), as_of_after_reset |
| R214–R217 | as_of_matches_live_reads_at_end_of_each_day (live reads captured each evening, then read back), as_of_overdue_exploited_criticality_then, random_walk_stage3_vs_model, sigkill_keeps_history_and_requires |
| R218 | as_of_validation_and_order (team scope, summary ops only, the same refusal with and without as_of) |
| R219 | as_of_reads_at_full_volume (180 days, 300 × 30, 600 advisories, 3000 releases with requires, 50 concurrent as_of reads, plan with 1000 slots) |
| R220 | import_stage2_export (exact replay of 14 pre-export answers incl. refusals), import_stage1_export |
| R221 | import_stage2_export (floor = highest accepted day 9, not the freeze bound 30 or a refusal; survives stage-3 export/import and SIGKILL), import_stage1_export |
| R222 | stage3_roundtrip_keeps_requires_and_history (as_of days 0–4, replay, requires in plans, 6 foreign documents), sigkill_keeps_history_and_requires |
| R223 | baseline_policy_matches_model: every plan of a POLICY=baseline build equals model3's starting policy. With seeds 1–3 that is 120 plans, 25 of which needed the multi-upgrade set step. |
| R224 | score3.py (not a pass/fail suite test) |
| D6 | as_of_validation_and_order |
| D7 | import_stage1_export |
| D8 | requires_validation |

For model3, I chose a tie-break that the spec leaves open. When more than one fewest-upgrade set exists, it picks the first in this order: set size, then packages sorted by (ecosystem, name), then versions oldest first. R223 allows any such set, so if a builder's baseline differs only on such a tie, that difference is not a defect.
