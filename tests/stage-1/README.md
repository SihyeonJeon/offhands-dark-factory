# Examiner suite — Exposure stage 1

Independent black-box tests written from `challenges/exposure/spec/stage-1.md` and
`ledger/stage-1.md` only (no product code, no supplied checks were read). Python 3 stdlib only,
nothing to install. The suite talks to the service only through its HTTP interface.

| File | What |
|---|---|
| `suite.py` | the tests; each names the ledger numbers it checks |
| `model.py` | executable reference model (versions, ranges, exposures, weights, summary, S§14 starting policy, S§1 rule 3/4 plan checker) |
| `score.py` | quarter-loss runner (R67/R77): same generated inputs against one or more builds and the in-process starting policy |
| `client.py` | HTTP client (records every latency; any non-`/_test/` request over 1 s fails the run, R12) |
| `refserver.py`, `selfcheck.sh` | examiner's own reference server, only to self-check the suite; not the product. It passes every test except the R12 volume timing (it pickles its whole state on each write). |
| `run_docker.sh` | builds `stage-1/`, starts it with `-e PORT` (2 vCPU, 3 GiB), times first healthy response, runs suite with SIGKILL restarts and score.py |

## Run

```sh
# against a running service (restart tests are skipped without --restart-cmd)
python3 tests/stage-1/suite.py --url http://127.0.0.1:8080
# with SIGKILL restart tests (R13, R73)
python3 tests/stage-1/suite.py --url http://127.0.0.1:8080 \
    --restart-cmd "docker kill -s KILL <ctr> && docker start <ctr>"
# a subset: by test name or ledger number;  --skip-slow drops the R12 volume test (~2 min)
python3 tests/stage-1/suite.py --url URL -k R29 -k idempotency
python3 tests/stage-1/suite.py --list          # tests and coverage by ledger number
# quarter loss vs the starting policy (prints each build's loss and plan-rule violations)
python3 tests/stage-1/score.py --url URL_A [--url URL_B] --seed 1 --seed 2 --seed 3
# the whole thing against the Dockerfile (heavy check: announce it)
tests/stage-1/run_docker.sh stage-1
```

Each test resets the service with `POST /_test/reset`, so the suite is order-independent.
Exit status is 0 only when no test failed and no request exceeded 1 s.

## Readings of the spec the suite relies on

- R26: JSON numbers with a fraction part (`1.0`, `2.0`) are not integers -> 422 (ledger R26).
- `/tokens` per lead decision D1: exactly one of `role` in {feed, scanner} or `team_id`. The answer for a role
  is checked only for `day` and for not repeating the token.
- Windows are compared as sets everywhere except `windows_returned_in_given_order`, which tests lead decision D2.
- Missing/invalid `Idempotency-Key` is placed with body validation: after 404 path ids, before stale_time (S§4 order).
- R60 (lead reading): a version change that stays exposed keeps `opened_day`/`fix_by` and updates `version`.
- R76: besides foreign documents, an export with one top-level field added or removed is "a document the
  service did not produce".
- Plans are checked against S§1 rules 3/4 by `model.check_plan`, never against one particular plan, except where
  rules 3/4 admit exactly one answer.

## Coverage by ledger number

```
R1   scan_replaces_and_orders, plan_rules_targeted, idempotent_replay_refusal_and_no_rollback, random_walk_matches_model
R2   exposure_open_close_reopen, concurrent_mixed_matches_model, random_walk_matches_model
R3   plan_rules_targeted, plan_never_downgrades_or_invents, random_walk_matches_model
R4   plan_rules_targeted, plan_never_downgrades_or_invents, plan_fills_slots_when_closable, random_walk_matches_model
R5   exposure_version_change_inside_range, concurrent_mixed_matches_model, random_walk_matches_model
R6   concurrent_same_key, concurrent_conflicting, concurrent_mixed_matches_model, random_walk_matches_model
R7   day_type_validation, day_float_integral_rejected, large_day_exact
R8   -- Not testable over HTTP: run_docker.sh builds stage-1/Dockerfile and starts it (RUN.md is read by the gate).
R9   -- run_docker.sh starts the image with -e PORT=<port> and waits for /health.
R10  -- Not testable through the public HTTP interface (a published port needs a network); left to the harness.
R11  concurrent_same_key, concurrent_conflicting, concurrent_mixed_matches_model, fifty_in_flight_under_a_second, volume_at_stated_maximum
R12  fifty_in_flight_under_a_second, volume_at_stated_maximum
R13  sigkill_restart_keeps_every_answer, restart_after_reset_and_import
R14  release_body_shapes, day_type_validation, day_required_everywhere, large_day_exact
R15  overdue_boundary_and_multipliers, stale_time_every_endpoint
R16  stale_time_every_endpoint, failures_do_not_raise_day
R17  plan_rules_targeted
R18  release_validation, advisory_validation, scan_validation
R19  exposure_open_close_reopen
R20  exposure_open_close_reopen
R21  advisory_validation
R22  release_validation, advisory_validation, scan_validation
R23  scan_replaces_and_orders, exposure_order
R24  health_no_auth
R25  unknown_path_ids_404, auth_missing_or_unknown_401
R26  tokens_invalid_bodies, release_body_shapes, day_type_validation, day_float_integral_rejected, advisory_validation, scan_validation, change_validation
R27  tokens_invalid_bodies, release_body_shapes, advisory_validation, scan_validation, change_validation
R28  unknown_path_ids_404
R29  check_order
R30  reset_replaces_everything, reset_invalid_changes_nothing, reset_needs_no_auth_and_accepts_empty_lists
R31  reset_invalid_changes_nothing, change_validation
R32  reset_replaces_everything
R33  auth_missing_or_unknown_401, permission_matrix
R34  permission_matrix
R35  team_sees_only_own
R36  tokens_success_shape, tokens_invalid_bodies
R37  tokens_unknown_team_404
R38  tokens_taken
R39  tokens_rotation, idempotency_scoped_to_caller
R40  release_validation, release_body_shapes, release_duplicates
R41  release_duplicates, concurrent_conflicting
R42  advisory_create_and_get, advisory_validation
R43  advisory_duplicate
R44  exposure_open_close_reopen
R45  exploited_flag
R46  advisory_create_and_get
R47  scan_replaces_and_orders
R48  scan_validation
R49  scan_validation
R50  scan_replaces_and_orders, windows_returned_in_given_order
R51  change_validation, windows_returned_in_given_order
R52  change_moves_weight_not_fix_by
R53  change_moves_weight_not_fix_by
R54  exposure_open_close_reopen, random_walk_matches_model
R55  exposure_version_change_inside_range
R56  fix_by_by_severity, large_day_exact, random_walk_matches_model
R57  exploited_flag, overdue_boundary_and_multipliers, random_walk_matches_model
R58  team_sees_only_own, exposure_order, random_walk_matches_model
R59  team_sees_only_own, exposure_pagination
R60  exposure_version_change_inside_range
R61  plan_basics
R62  plan_basics
R63  plan_rules_targeted
R64  plan_rules_targeted
R65  change_moves_weight_not_fix_by, overdue_boundary_and_multipliers, random_walk_matches_model
R66  change_moves_weight_not_fix_by, overdue_boundary_and_multipliers, random_walk_matches_model
R67  -- score.py (quarter loss of the service's plans vs the S§14 starting policy on the same generated inputs).
R68  idempotency_key_required
R69  idempotency_scoped_to_caller
R70  idempotent_replay_success_every_endpoint, idempotent_replay_refusal_and_no_rollback, idempotent_replay_no_second_effect, concurrent_same_key
R71  idempotency_key_reuse
R72  replay_beats_stale
R73  sigkill_restart_keeps_every_answer
R74  export_import_roundtrip, import_mid_plan_day
R75  export_import_roundtrip, import_mid_plan_day
R76  import_foreign_documents
R77  -- score.py; the held quarters of world_1.py are the harness's measure.
R78  -- Provenance; not testable through the API.
D1   -- tokens_success_shape, tokens_invalid_bodies (role in feed/scanner or team_id).
D2   windows_returned_in_given_order
```
