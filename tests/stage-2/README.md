# Examiner suite — Exposure stage 2

Independent black-box tests written from `spec/stage-2.md`, `spec/stage-1.md` and `ledger/stage-2.md`
(no product code read; `world_2.py` was opened only after these tests existed, to drive `score2.py`).

| File | What |
|---|---|
| `suite2.py` | 23 stage-2 tests tagged R101–R141, D3–D5; `--stage1-tests` also runs all 60 stage-1 tests against the stage-2 service |
| `model2.py` | reference model: version grammar/order for plain, wren, heron, crane; same-version; slots; yanks; freezes; S2 starting policy; rule 3/4 checker |
| `refserver2.py` | examiner's own reference server (model2 + minimal dashboard), only to self-check the suite and as an independent starting-policy baseline for `score2.py` |
| `score2.py` | plays `world_2.make_quarter(seed)` via `world_2.World(...).play()` against a baseline and one or more builds; prints losses and `held.quarter_score` |

## Run

Use the starfield venv python (it has Playwright; Chrome is `/usr/bin/google-chrome`):

```sh
PY=/data/darkfactory/run1/starfield-buildathon-2026/.venv/bin/python
# stage-2 tests, stage-1 tests, SIGKILL restarts, R128 against a running stage-1/ 09a4835 service
$PY tests/stage-2/suite2.py --url http://127.0.0.1:PORT --stage1-tests \
    --restart-cmd "docker kill -s KILL <ctr> && docker start <ctr>" --stage1-url http://127.0.0.1:PORT1
$PY tests/stage-2/suite2.py --url URL -k R117 -k dashboard      # subset by name or ledger number
python3 tests/stage-2/suite2.py --list                           # coverage by ledger number
# quarter loss on world_2 quarters (baseline = refserver2.py or the product with -e POLICY=baseline)
python3 tests/stage-2/refserver2.py --port 18097 &
$PY tests/stage-2/score2.py --baseline http://127.0.0.1:18097 --url URL --seed 1 --seed 2
```

Without `--stage1-url`, R128 is skipped; without Playwright, the dashboard tests are skipped (never passed).

## Readings the suite relies on

- R109: "same version" via each ecosystem's order; chains and same-version pairs in `CHAINS`/`SAME` are checked through
  range validation (`introduced` must be strictly older than `fixed`) and through exposure membership.
- D3: wren numeric pre-release identifiers are newer than alphanumeric ones.
- R117–R119: plans are judged by `model2.check_plan` (rule 3/4 with slot counting), never against one particular plan.
- R128: replays of pre-export keys must equal the stage-1 answers exactly (status and JSON, no ecosystem fields).
- R132/R137: "no part of the fleet shown" = no visible element whose `data-testid` starts with `summary-` or `exposure-`.
- R135: the rows are the direct children of the `exposures` element.
- R138 (lead quality rule): checked only as "no horizontal overflow at 375 px and 1280 px" and an empty fleet showing 0.
- When the stage-1 tests run against stage 2, `"ecosystem": "plain"` beside a package is stripped before stage-1
  comparisons; R103 itself is tested by the stage-2 tests.

## Coverage by ledger number

```
R101  same_name_distinct_packages, import_stage1_export
R102  ecosystem_value_validation, same_name_distinct_packages
R103  same_name_distinct_packages, yank_basics, import_stage1_export
R104  same_name_distinct_packages
R105  ecosystem_value_validation, exposures_ecosystem_filter
R106  version_grammar_per_ecosystem, version_grammar_in_ranges_scans_yanks
R107  version_grammar_per_ecosystem
R108  version_grammar_per_ecosystem
R109  same_name_distinct_packages, version_orders_via_range_validation, version_orders_via_exposure, same_version_shares_slot_across_ecosystem_packages, yank_basics
R110  version_orders_via_exposure
R111  version_grammar_per_ecosystem
R112  version_orders_via_range_validation, version_orders_via_exposure
R113  version_grammar_per_ecosystem
R114  version_orders_via_range_validation, version_orders_via_exposure
R115  version_grammar_per_ecosystem
R116  version_orders_via_range_validation, version_orders_via_exposure
R117  shared_slots_example, plain_upgrades_take_own_slots, same_version_shares_slot_across_ecosystem_packages, slots_fill_when_closable_random
R118  shared_slots_example, plain_upgrades_take_own_slots, yanked_never_planned_but_scannable, freeze_blocks_plans_inclusive, random_walk_matches_model
R119  shared_slots_example, plain_upgrades_take_own_slots, same_version_shares_slot_across_ecosystem_packages, slots_fill_when_closable_random, random_walk_matches_model
R120  yank_basics
R121  yank_basics
R122  yank_auth_idempotency_stale
R123  yanked_never_planned_but_scannable
R124  yanked_never_planned_but_scannable
R125  freeze_validation_and_auth
R126  freeze_validation_and_auth, freeze_idempotency_per_team
R127  freeze_blocks_plans_inclusive
R128  import_stage1_export
R129  stage2_roundtrip
R130  dashboard_flow
R131  dashboard_flow
R132  dashboard_flow
R133  dashboard_flow
R134  dashboard_flow
R135  dashboard_flow, dashboard_states_and_cap
R136  dashboard_flow, dashboard_states_and_cap
R137  dashboard_flow
R138  dashboard_empty_and_phone_width
R139  random_walk_matches_model
R140  yanked_never_planned_but_scannable, random_walk_matches_model
R141  -- score2.py plays world_2.make_quarter against builds and a starting-policy baseline service (refserver2.py or POLICY=baseline).
D3    version_orders_via_range_validation, version_orders_via_exposure
D4    freeze_validation_and_auth
D5    dashboard_flow
```
