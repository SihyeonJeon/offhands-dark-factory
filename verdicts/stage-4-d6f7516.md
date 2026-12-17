# Stage 4 gate decision on d6f7516

**Rejected on timing.** Revision d6f7516fa4f2d737bc1ac1016ddeee65d47c89ab, ledger b1ed61e plus earlier requirements, gate tools 0966281, examiner suite pinned at dc30f2c.

## Blocking findings

* R12/R331. On the exclusive HTTP baseline run, shared seed 672 at world_4.largest("shared"), day 150, POST /plans with `{"day":150,"slots":18}` timed out. The client raised `WorldError: POST /plans: no response within 1 s` at 1,001.55 ms elapsed. Expected 201 within one second. The exported journal later contained the request with status 201 and 142 moves. The measurement is time to client timeout. Completion latency and root cause remain unknown.
* Additional room threshold. The lead requested blocking above 800 ms. Standard largest 168, day 163, POST /acceptances for d262 and ADV-0143 until 193 returned 201 in 864.20 ms. Shared 641, day 69 POST /deployments/d086/scans returned 200 in 804.18 ms (on time, call 5532). Replay that quarter from reset for the exact package list. Both requests met the specification's one-second limit. Reset between these two quarters took 829.76 ms, above the room threshold but within its separate ten-second spec allowance.

## Checks and reproduction

Scratch files reside in /data/darkfactory/run1/band-work/checks. Run with the challenge venv, PYTHONPATH pointing at challenges/exposure/test. The clean clone is gate4-clean. Stages 1–3 matched cf5c857.

* In /data/darkfactory/run1/starfield-buildathon-2026, `python -m harness run --track exposure --repo /data/darkfactory/run1/band-work/checks/gate4-clean --stage 4 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s4-01` claimed Stage 4, 8+12+6+6 passed.
* In gate4-clean/stage-4, `docker build -t exposure-4 .` then `docker run --name exposure-4 -p 8080:8080 -e PORT=8080 exposure-4` produced d1c4e3d8f107 and health 200 within 6 s.
* In checks, `bash gate4-preflight.sh` showed no competing simulator or container. `bash gate4-run.sh baseline -e POLICY=baseline` ran the clean image at 2 CPUs, 3 GiB, port 18484. The HTTP wrapper gate4-timed.py calls gate/stage-4/quarters.py. Use a fresh reference directory on rerun. Full order from reset was standard 137, standard largest 168, shared 641, shared largest 672. For the isolated failing input use `python -u gate4-timed.py ../exposure-run1/gate/stage-4 http://127.0.0.1:18484 baseline "$(mktemp -d)" --profile shared --size largest`. Preserve the sequence above for cross-quarter effects.
* Baseline audits passed on 137, 168 and 641 with losses 264,234,451, 1,512,873,475 and 215,370,654. Standard largest day 179 plan took 152.38 ms. Shared largest stopped before day 179. No competing simulation or second container was observed on failure.
* `python gate4-peaks.py gate4-baseline.out` gives per-case ranks. Across completed and partial cases, five slowest acceptances took 864.20, 628.12, 458.79, 435.12 and 407.25 ms. Five slowest late scans took 58.76, 23.84, 20.26, 17.56 and 14.59 ms. Slowest known read was 121.08 ms.
* The earlier contended seed 137 acceptance for d001, ADV-0183, day 47, until 77 took 1,002.94 ms while score4.py ran. It returned 201 in 3.67 ms in the exclusive run. The decision excludes the contended result.

## Remaining evidence

The simulator aborted on the timeout. The gate released CPU and Docker for profiling. Recheck the exact requests, then complete the profiles, comparisons, dense load, both history floors, restart, browser, examiner and mutation passes on the replacement. No claim about default-policy latency or unseen inputs follows from these baseline results.
