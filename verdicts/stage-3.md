# Stage 3 gate review

Product `cf5c857535f336945d66e0097e0c6a6780178187`, ledger `7a4ebb3` plus inherited requirements, examiner `bf4ed0f` (executable batch `8a52c6d`), gate tools `1ba5a51`. The initial d068cb7 run was superseded. Its result is historical only.

## Reproduction and scope

Use the challenge virtual environment in `/data/darkfactory/run1/starfield-buildathon-2026`. Scratch paths below are relative to `/data/darkfactory/run1/band-work/checks`. S is the clean detached gate3-speed clone, G is gate3-code/gate/stage-3 at 1ba5a51, PYTHONPATH is the challenge's challenges/exposure/test directory. URL is http://127.0.0.1:18483. Use fresh scratch paths and disposable services.

* From the challenge checkout, `python -m harness run --track exposure --repo "$S" --stage 3 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s3-02` claimed stage 3 with 8 + 12 + 6 passing on the new folder. The earlier gate-s3-01 got the same result. Git tree comparisons against 09a4835 and b0f0b12 found no changes to either closed folder.
* From the clean stage-3 directory, `docker build -t exposure-3 .` and `docker run --name exposure-3 -p 8080:8080 -e PORT=8080 exposure-3` built 4ef717bb9c18. GET /health returned 200 within 5 seconds. The following measurements used that image with 2 CPUs and 3 GiB, confirmed by docker inspect.
* Reviewed validation.py for same-ecosystem ranges, keys and uniqueness, history.py for root reachability and end-of-day records, fleet.py for dated risk and scans, server.py for validation order and durable replay. The speed change touched only fleet.py and planning.py. It updates reverse requirements when moves are accepted and checks both endpoints against the joint result. No test input recognition found. R78 source provenance rests on review of the submitted files and history.

## R12, R209–219, R223–224

`bash gate3-run.sh baseline -e POLICY=baseline` then `bash gate3-run.sh default` ran `python -u gate3-timed.py "$G/quarters.py" "$URL" POLICY gate3-ref` with POLICY replaced by the corresponding name. The wrapper times the simulator HTTP requests. All 12 world_3 audits passed. Each pair had matching input SHA-256 and lower default loss. Scores use held.quarter_score. Times are milliseconds, baseline / default.

| Profile | Seed | Days | Baseline loss | Default loss | Score | Peak plan | Day 179 plan |
|---|---:|---:|---:|---:|---:|---:|---:|
| standard | 713 | 90 | 178,773,674 | 62,430,487 | 65.1 | 140.8 / 111.4 | – / – |
| standard | 744 | 180 | 1,482,616,596 | 436,361,747 | 70.6 | 540.8 / 350.9 | 214.1 / 91.2 |
| shared | 2041 | 90 | 266,455,814 | 80,628,242 | 69.7 | 831.3 / 75.8 | – / – |
| shared | 2072 | 180 | 1,783,092,865 | 408,539,561 | 77.1 | 391.7 / 296.0 | 154.5 / 65.3 |
| staggered | 9077 | 90 | 246,188,048 | 47,845,067 | 80.6 | 889.6 / 143.4 | – / – |
| staggered | 9108 | 180 | 1,091,129,876 | 207,050,909 | 81.0 | 374.2 / 226.0 | 124.7 / 36.1 |

Slowest ordinary simulator calls were 908.2 ms baseline and 604.4 ms default. See gate3-baseline.out and gate3-default.out. The default runs checked each daily summary against the world and 900 further historical requests in synchronized batches of 50. All matched, peaking at 441.9 ms. The simulator audit also paged historical exposures and checked deployments on sampled days.

`python -u gate3-load.py` populated 20 teams, 300 deployments, 30 installed packages per deployment, 100 packages, 3,000 releases and 600 advisories, yielding 180,000 open exposures. With 50 simultaneous requests per route, historical summary, deployment and 500-row page peaked at 116, 124 and 385 ms. Day 179 with 1,000 slots returned one 201 with 9,000 moves in 400 ms and 49 already-planned conflicts. Slowest 481.1 ms. Export peaked at 181 ms, reset at 893 ms, import took 1.683 s. See gate3-load.log.

## Migration, compatibility and interface

* `python "$G/takeover.py" http://127.0.0.1:18482 "$URL"` from the frozen Stage 2 image replayed eight exact answers twice. The floor stayed at accepted day 5 through native export/import despite a freeze to day 12 and a refusal dated 70. `python gate3-restart.py "$G" http://127.0.0.1:18482 "$URL"` verified the floor and replay after SIGKILL too.
* `python "$G/probe.py" "$URL"` passed cyclic via, historical roots, two versus three slots and missing dependency checks. `python gate3-edges.py "$G/../stage-2" "$URL"` allowed both moves when the parent removed a constraint and only the parent when it introduced one.
* `python "$G/../stage-2/dashboard.py" "$URL" gate3-screens` passed Chromium at 390×844 and 1440×900. Reviewed 24 masked captures. The access form hid fleet data initially and on error or revocation. Loading was visible. Cards on mobile and rows on desktop showed open, exploited and overdue states. All ecosystems, individual filters, the first 50 of 56, empty results and refresh retaining Heron were correct.
* `bash gate3-exam.sh` ran `python -u gate3-suite/tests/stage-3/suite3.py --url "$URL" --stage1-tests --stage2-tests --stage1-url http://127.0.0.1:18481 --stage2-url http://127.0.0.1:18482 --baseline-url http://127.0.0.1:18484 --restart-cmd 'docker kill -s KILL gate3-default && docker start gate3-default'`. 108 passed (60 + 23 + 25), zero skips or failures, 15,454 requests, peak ordinary 264 ms. Includes R201–223, D6–8, starting policy differential, both prior imports, history after restart and inherited API checks. See gate3-exam.log.

## Test sensitivity and planner comparison

`python "$G/mutations.py" "$S/stage-3" gate3-mutants` and `python -u gate3-mut.py probe sample exam` ran isolated scratch processes. Control passed gate probes, 26 shipped checks and 12 focused R205–212 tests. The baseline-only differential was skipped in the mutation subset and passed in the full suite. Both gate and examiner caught 6/6 faults. Shipped tests caught 4/6, missing omitted root self and one-hop-only traversal. All caught extra nonroots, dropping each side of a joint upgrade and skipping joint fixes. See gate3-mut.out.

`python -u gate3-paired.py` used quick3.run and both clean copies of Fleet.plan and planning.py. All 645 ordered lists matched d068cb7 on the same state, including largest seed 4 for all three default profiles and 35 days per profile on reduced baseline seed 5. This is a separate in-process comparison. Scoring above used HTTP exclusively.

## Decision

**Accept cf5c857. No blocking ledger findings.** The measurements cover sampled inputs. No competing Docker run occurred. Other participants' local Python simulations overlapped parts of the quarter runs despite requests to pause, so those timings include potential host contention. All observed requests remained within their limits. The separate dense burst ran after the other scoring process ended. Worst-case dependency search outside these workloads and performance on unseen seeds remain unverified.
