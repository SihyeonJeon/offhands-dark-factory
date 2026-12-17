# Stage 4 gate decision on a48bc8f

**Rejected under R12 and R331.** Product a48bc8f1a28f16a7061a9363d41cb43fa78b3c50, ledger a7eedc7 plus inherited requirements. Examiner 10ba27c is assigned separately after the gate release. No examiner result is assumed here.

## Blocking historical reads

Spec §2 allows 50 requests in flight. Ordinary requests must finish in under one second. The team also requires at most 800 ms after subtracting overlapping client GC. All times below are milliseconds.

| 50 simultaneous GETs, each returned 200 | Max raw | Max adjusted | Over 1 s raw | Over 800 ms adjusted |
|---|---:|---:|---:|---:|
| /summary?as_of=0 through 49 | 1797.52 | 1797.30 | 42 | 43 |
| /summary?as_of=170&known=179 | 1107.82 | 1107.82 | 6 | 19 |

First peak was day 32, generation 0 overlap 0.22 ms. Second peak was worker 18 with zero GC. Both saves were zero. No WAL write exception applies. Logs preserve every raw and adjusted result. Process snapshots taken after the batches show no ffmpeg, some D-state processes, and cannot establish load at the exact instant of a stall.

From /data/darkfactory/run1/band-work/checks/gate4-v3logs with the challenge venv active and the timing wrapper at ../gate4-watch.py, run bash full.sh on a fresh container. It runs dense.py until the first assertion on pastSummary. Then run python -u remaining.py on that same instance. See dense.out, dense.log and remaining.log. The failing run used a 2 CPU, 3 GiB container. Image aa993783cd78 matches the clean build. Reuse the stopped container name only after renaming it.

The fixture fills 20 teams, 300 deployments, 100 packages, 3,000 releases, 30 installed packages per deployment, 600 advisories and 180 days. To grow the journal, each day 1–179 has 80 legal criticality changes and one scan. At 180,000 open exposures with 142,350,152 WAL bytes, it sends 50 day-165 scans, then known summaries and pages, then 50 distinct historical summaries. The second failure follows daily planning, 50 exploit flags, 50 acceptances and 50 amendments. The measurements cover a valid high-change workload beyond the sampled simulator traffic. Late scans peaked at 416.39, known summaries and pages at 394.04 and 398.26, historical deployments and pages at 129.06 and 474.37, and plans at 508.72 (one 201, 49 conflicts).

Investigation lead only. server.py serializes dispatch. history.py:41–48 copies open rows for history, and :169–172 memoizes by deployment and row identity. fleet.py:112 clears cached totals on scans and amendments. Profile repeated subtotal computation across criticality changes and the lock wait. No profiling proof of the root cause yet.

## HTTP verification

Clean checkout ../gate4-v3, git diff cf5c857 -- stage-1 stage-2 stage-3 empty. RUN.md docker build -t exposure-4 . and docker run --name exposure-4 -p 8080:8080 -e PORT=8080 exposure-4 returned health 200 within 4 s. Only server.py changed since 7c8af41. SQLite WAL auto-checkpoint is disabled and a TRUNCATE checkpoint precedes replacement.

bash run.sh default then bash run.sh baseline -e POLICY=baseline with challenge test directory on PYTHONPATH. Each fresh driver uses gate4-instrument.py with a diagnostic 10 s timeout to capture overruns and a read-only wrapper around Service.save. See default.out, baseline.out and per-profile logs. Both largest default workloads matched the reference digests and fresh baseline losses. Six world audits passed and 500 concurrent historical checks matched. Scope follows the lead's narrowed review.

| Profile and seed | Baseline loss | Default loss | Score | Baseline peak raw / adjusted | Default peak raw / adjusted |
|---|---:|---:|---:|---:|---:|
| Standard 137 | 264234451 | — | — | 288.15 / 105.54 | — |
| Standard 168 | 1512873475 | 665986231 | 56.0 | 860.59 / 335.29 | 471.84 / 332.87 |
| Shared 641 | 215370654 | — | — | 206.86 / 124.19 | — |
| Shared 672 | 1827636220 | 544494408 | 70.2 | 365.45 / 365.45 | 583.77 / 583.77 |

Peaks are independent maxima including history. Baseline 168 acceptance q160-19026 had 858.70 ms generation-2 client GC, 1.90 adjusted and 0.15 save. Snapshot had no ffmpeg or D-state process. Reset before default shared took 885.91 ms within its 10 s budget. Default shared scan d069 day 98 spent 580.94 in save. Day 179 plans baseline/default were 335.29/62.47 standard and 365.45/65.60 shared.

| Replay | Status | Raw = adjusted | Save |
|---|---:|---:|---:|
| Default 168 q30-3403 scan | 200 | 2.44 | 0.18 |
| Default 168 q132-14826 advisory | 201 | 3.19 | 0.16 |
| Baseline 137 day 47 acceptance | 201 | 2.42 | 0.15 |
| Baseline 168 #23186 acceptance | 201 | 1.85 | 0.14 |
| Baseline 641 #5532 scan | 200 | 4.21 | 0.26 |
| Baseline 672 day 150 plan | 201 | 176.48 | 0.21 |

The builder's earlier in-process 885.54 ms peak cannot be uniquely located. ../builder4-speed/walrun.py retains only a maximum and selected requests. The largest logged ordinary save on that seed was 23.12 ms and after.strace has several gaps exceeding 885 ms. The isolated-client default run on that seed never reached that peak. The prior advisory stall is still unexplained.

## Persistence

Default largest standard/shared WAL sizes were 172216032/247175312 bytes. Peak container memory was 554070016 bytes and disk had at least 12 GiB available at sampled boundaries. WAL growth without replacement is unbounded. WAL NORMAL can lose recent transactions on host power loss.

python -u recover.py after remaining.py killed the dense container with 32 writers active and a pre-burst WAL of 144850992 bytes. Health 200 returned in 5.83 s against 60 s. Before retries every one of the 18700 prior rows matched, all 190 acknowledged writes were in the journal and the last state matched. All 190 retries returned the exact status and bytes. See recover.log.

## Shipped checks and import

From the challenge venv, python -m harness run --track exposure --repo /data/darkfactory/run1/band-work/checks/gate4-v3 --stage 4 --mode isolated --out /data/darkfactory/run1/band-work/checks/gate-s4-02 claimed Stage 4 with 8+12+6+6 passed. bash take.sh used clean Stage 2, 3 and 4 containers. Both the Stage 3 import and Stage 2 → 3 → 4 chain passed exact reply replay and native round trip through SIGKILL. The as_of minima remained 0 and 2 respectively, scan and known minima both 5.

The two dense bursts can also be reproduced with the committed gate/stage-4/dense.py and remaining.py on port 18484 with gate4-watch.py mounted as /watch.py and command python -B /watch.py. Use container name gate4-dense3 for dense.py and recover.py. After a fix allows dense.py to complete the first burst, run remaining.py on the same instance just as on failure.
