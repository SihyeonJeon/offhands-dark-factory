# Stage 4 gate on 3f5d6fa

**Accepted for the requested gate checks.** No blocking failure reproduced.
Product `3f5d6fa4b37428398fef1f51458eefe12eff3b32`, ledger `6ae95a2` R301–331 and D9–14 plus inherited limits. The lead assigned examiner suite d7e9fc5 separately after release. This review covers the requested blocking checks.

Under /data/darkfactory/run1/band-work/checks, gate4-v4 is the clean checkout and gate4-v4logs contains scripts and logs. The stage-4 diff from a48bc8f touches only history.py. Metadata changes share unchanged rows until an exposure changes. Summary reuse depends on mutation sequence, day and known. `git diff --exit-code cf5c857 -- stage-1 stage-2 stage-3` was empty.

From stage-4, `docker build -t exposure-4 .` produced 1fa104d39206. `docker run --name exposure-4 -p 8080:8080 -e PORT=8080 exposure-4` reached HTTP 200 within 6 s. Load tests had 2 CPUs and 3 GiB, sequentially with the room CPU reserved. A read-only mounted wrapper timed Service.save. The HTTP driver allowed 10 s for observation and retained the 1 s raw and 800 ms adjusted ordinary thresholds. Adjusted times subtract client GC overlap and can include concurrent server work in that subtraction. The cold copies, startup, harness and takeover used the normal entrypoint.

## R12 and R331

From gate4-v4logs with the challenge venv and exposure test directory on PYTHONPATH, `bash full.sh` ran dense.py and remaining.py in order on a fresh container. Day 179 had 180,000 exposures and 80 criticality changes per day from day 1. All 19 bursts had expected statuses including one plan creation and 49 conflicts. The varied summaries after 50 late scans fell from 1797.52 ms to 243.77 ms raw. Corrected summaries after flags, acceptances and amendments fell from 1107.82 to 251.95 ms. The WAL ended at 144,850,992 bytes. Initial single summary took 225.64 ms.

`python aggregate.py dense.log remaining.log` gives independent maxima in milliseconds.

| Burst of 50 | Raw | Adjusted |
|---|---:|---:|
| late | 620.78 | 620.78 |
| knownSummary | 268.14 | 268.14 |
| knownExposures | 482.51 | 482.51 |
| pastSummary | 243.77 | 243.23 |
| pastDeployment | 273.41 | 273.41 |
| pastExposures | 336.75 | 336.58 |
| health | 83.42 | 83.24 |
| summary | 92.41 | 92.23 |
| exposures | 346.92 | 346.73 |
| empty | 259.28 | 259.09 |
| deployment | 121.06 | 120.91 |
| advisory | 107.23 | 107.07 |
| plan | 475.27 | 474.96 |
| lateFlag | 91.13 | 89.45 |
| accept | 109.19 | 109.03 |
| amend | 314.53 | 314.37 |
| corrected | 251.95 | 251.78 |
| before | 142.63 | 142.4 |
| withdraw | 280.05 | 279.25 |

## Largest quarters

`bash run.sh default` and `bash run.sh baseline -e POLICY=baseline` each ran shared 672 then standard 168, 180 days each, in separate policy containers. All four world_4 audits passed. The default driver's reference losses were confirmed by this baseline rerun on matching input digests. All 500 additional history reads matched. Standard loss fell from 1,512,873,475 to 665,986,231 (56.0) and shared from 1,827,636,220 to 544,494,408 (70.2).

`python summary.py` reads the individual HTTP timing logs. Times below are ms. Save is for the adjusted peak. The three acceptance peaks included generation 2 client collections of 660.21, 495.45 and 332.18 ms respectively.

| Policy and profile | Raw peak and route | Adjusted peak and route | Save | Day 179 plan |
|---|---|---|---:|---:|
| Default standard | 662.989 acceptance day 161 | 409.036 plan day 171 | 0.303 | 66.591 |
| Default shared | 544.167 exposures as_of=29 limit=500 | 544.167 same | 0 | 64.471 |
| Baseline standard | 497.915 acceptance day 112 | 461.387 plan day 163 | 0.343 | 104.421 |
| Baseline shared | 334.381 acceptance day 105 | 309.165 plan day 147 | 0.196 | 90.851 |

Only inter-quarter resets exceeded 800 ms, at 1.11017/1.10998 s default and 0.93004/0.92995 s baseline, within 10 s. No ordinary HTTP call reproduced the builder's unattributed in-process 1165/972 ms peaks. Their cause remains unknown. Default standard scan q30-3403 and advisory q132-14826 took 2.587 and 5.234 ms with 0.192 and 0.175 ms in save. Baseline shared day 150 plan and standard acceptance 23186 took 164.294 and 2.298 ms with 0.232 and 0.157 ms in save.

## R11–13 and D13–14

`python recover.py` on the restarted dense service killed the container with 32 writers active. Health returned in 4.553 s. Before retries, the export retained 18,700 prior rows and all 194 acknowledged updates. All 194 replies replayed exactly and 51 warm and cold historical summaries matched.

`python checkpoint.py 1657c1c687f4 dense` and `python checkpoint.py 700887fa7aea standard` copied each killed database and WAL to two fresh containers. Each operation began with the full WAL shown below. Reset used the original configuration and import used the other copy's export. Both returned 204, reduced WAL size and passed the resulting summary check. The standard probe first requested absent d000 (404), then repeated from the untouched snapshot with d001. See cold-dense.log and cold-standard2.log.

| Fixture | WAL before each, bytes | Health s | First summary ms | Slowest of five reads ms | Replacement s |
|---|---:|---:|---:|---:|---:|
| Dense reset | 146461912 | 4.428 | 80.53 | 98.04 | 0.461 |
| Dense import | 146461912 | 4.529 | 79.15 | 96.86 | 4.353 |
| Standard reset | 257582432 | 7.446 | 31.02 | 31.02 | 0.807 |
| Standard import | 257582432 | 8.137 | 19.21 | 19.35 | 7.726 |

Default shared WAL was 161425752 bytes. Largest sampled quarter memory peak was 543248384 bytes with at least 11 GiB disk available. WAL growth without replacement can exhaust disk. WAL NORMAL can lose recent commits under host power loss. The recovery checks cover container kills.

## Shipped checks and transfer

From the challenge venv, `python -m harness run --track exposure --repo /data/darkfactory/run1/band-work/checks/gate4-v4 --stage 4 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s4-03` passed 8+12+6+6 and claimed Stage 4. `bash take.sh` passed Stage 3 to 4 and chained Stage 2 to 3 to 4 with as_of floors 0 and 2 respectively, scan and known floors 5, exact replay and round trip through SIGKILL.

This decision covers the lead's specified retest. Staggered and interrupted quarters, mutation coverage and browser states were outside this run. The shipped harness is a subset of judging.
