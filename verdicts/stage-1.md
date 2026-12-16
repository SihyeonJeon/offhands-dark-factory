**ACCEPTED** for Stage 1. No blocking findings or reproduced open risks.

# Exposure Stage 1 review

Product 09a48359e4374dd5e984e3cb04195c997edaaa7a, ledger f377d71. Earlier 5d0b250 also passed the shipped checks. Only the newer product is assessed below. All scratch paths are relative to /data/darkfactory/run1/band-work/checks. Scripts were run with the challenge checkout's .venv and challenges/exposure/test on PYTHONPATH.

## Delivery and review

* From the challenge root, ran `python -m harness run --track exposure --repo /data/darkfactory/run1/band-work/checks/gate1b --stage 1 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s1-02`. Exit 0, 8/8 Stage 1 checks, claimed stage 1. First run on original repository at 5d0b250 produced gate-s1-01 with 8/8.
* R8–13, R24. In a clean detached clone at gate1b/stage-1, ran `docker build -t exposure-1 .` and `docker run --name exposure-1 -p 8080:8080 -e PORT=8080 exposure-1`. Built fad6cf73431c. GET /health returned 200 with status ok within three seconds. Stopped my container after the probe. Separate measurements used the same image with `--cpus=2 --memory=3g -p 127.0.0.1:18481:8080 -e PORT=8080`. Docker inspect confirmed 2000000000 nanoCPUs and 3221225472 bytes.
* Read Dockerfile, RUN.md, DESIGN.md, validation.py, fleet.py and server.py. R1–7, R14–67. Deployment state follows scans. Exposure reconciliation retains uninterrupted opening dates. Validation precedes replay and state checks. Integer arithmetic and ordered range boundaries agree with the ledger. D1 role and team bodies are mutually exclusive. D2 lists retain their order. No input recognition seen. R78 design and commit references identify CPython infrastructure and challenge material. Historical provenance can only be checked from available records.
* R3/R4. `PYTHONPATH=gate1b/stage-1 python -B gate-choice.py` passed 1,000 deterministic randomized range fixtures. Enumerated all newer releases independently for each eligible deployment and checked full closer coverage with excess slots. The planner's pruning of targets when the latest is clean retains a legal closer. The request-local cache uses current version, package, gap and deadlines. Criticality is applied after lookup.
* R68–76. The service serializes dispatch, journals answers before responding and reconstructs accepted mutations and refused replies. Summary and snapshot caches invalidate on journal writes. The export checksum detects accidental changes. It provides no sender authentication. The spec leaves encoding to the service.

## R11–12, R67 and R77

Ran `python -u gate-quarter.py` with POLICY=baseline and POLICY=default, one container at a time, using world_1.make_quarter, World.play and audit. The baseline code follows §14 by grouping each pair's top-ranked closer and choosing its oldest safe newer release. Both runs audited all three quarters successfully. Scores use held.quarter_score. The gate chose these seeds independently. Finite sampling cannot establish dominance on all possible seeds.

| Seed | Profile | §14 loss | Default loss | Score | Slowest baseline / default request |
|---|---|---:|---:|---:|---|
|713|90 days|51,178,432|28,030,160|45.2|29 / 29 ms|
|2041|90 days|84,810,474|36,809,711|56.6|33 / 28 ms|
|9077|world_1.largest(), 180 days|257,789,927|129,930,822|49.6|127 / 43 ms|

`python -u gate-load.py` on the capped default container used 20 teams, 300 deployments, 100 packages, 3,000 releases, 600 advisories, 30 packages per deployment. All deployments ran all affected packages. The summary matched 180,000 exposures and 81,000,000 risk. Two batches of 50 synchronized reads had zero timeouts, maximum 166 ms for summary and 345 ms for exposures limit 500. Day 179 plan with 1,000 slots returned 1,000 upgrades in 129 ms. Reset took 94 ms, export 16 ms, identical reimport 5 ms. Separate suite checks restore changed state.

## Independent suite and test sensitivity

* Suite 73d0bf2, product 09a4835. Ran `python gate-suite/tests/stage-1/suite.py --url http://127.0.0.1:18481 --restart-cmd 'docker kill -s KILL gate1-suite && docker start gate1-suite'` against a fresh capped container. Exit 0, 60 passed, 0 failed, errors or skips. 6,574 calls, slowest ordinary request 245 ms. See gate-suite.log for ledger tags. This includes the concurrency and volume checks, R13/R73 SIGKILL, R29 ordering, R68–72 replay, R74–76 transfer and D1/D2. R8–10 and R67/R77–78 have independent evidence above.
* Suite a189a5a changed only the self-check helper and three test bodies since 73d0bf2. Re-ran those tests on a fresh host process at port 18490 using `-k tokens_success_shape -k scan_replaces_and_orders -k exposure_version_change_inside_range`. All three passed in 46 requests. This was a delta check, not a second full container run.
* Ran `python gate-mut.py sample` and `python gate-mut.py suite`. Each run starts fresh host scratch copies, changing one line each. Sample used `python -m pytest -p harness.plugin -q challenges/exposure/test/stage_1 --base-url http://127.0.0.1:18489 --implementation-stage 1`. Examiner a189a5a used suite.py with the same URL and `--skip-slow -x`. Shipped checks caught 2/5 and examiner caught 5/5.

| Deliberate fault | Shipped | First examiner failure |
|---|---|---|
| Severity 90 gets 30 days | missed | fix_by_by_severity |
| Overdue at equality | missed | overdue_boundary_and_multipliers |
| Always empty plan | caught | change_moves_weight_not_fix_by |
| Disable replay lookup | missed | check_order |
| Allow reads across teams | caught | team_sees_only_own |

The 50-way load results cover the two specified read batches, not every possible mixed workload. The finite simulations establish performance only for the measured quarters. No product or examiner files changed during the review in their respective pinned checkouts.
