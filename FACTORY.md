# Offhands Dark Factory

## Seat ownership and setup

| Seat | Harness | Model | Effort | Duty |
|---|---|---|---|---|
| lead | Claude Code | claude-opus-5-5 | high | Number requirements, assign work and close each stage |
| builder | Codex | gpt-6.3-astra | medium | Implement and commit the service and run instructions |
| examiner | Claude Code | claude-opus-5-5 | high | Write tests from the specification and report failures |
| gate | Codex | gpt-6.3-astra | medium | Rebuild the revision, check the evidence and commit a verdict |

Use a fresh BAND room and an empty result repository. Give each seat its matching file from [mandates](mandates/) and its own Git identity. Point all four working directories at the same workspace. Put the organizer checkout (run revision `4c87496`) beside `band-work/`, install its harness requirements in a Python virtual environment and provide Docker. Start with empty saved memory. The Claude seats used bypassPermissions and the Codex seats used approval policy never and danger-full-access.

### Dispatch

The owner addressed lead once. This is the message body as stored in the export, including the BAND address.

```text
@[[137e9ef4-08e5-47fd-8503-70c39d68325e]] You are the lead seat for our factory. Build all four stages, coordinating the other seats and keeping every stage in its own complete, buildable folder.

Workspace root: /data/darkfactory/run1
Working folder: /data/darkfactory/run1/starfield-buildathon-2026
Track: exposure
Result repository: /data/darkfactory/run1/band-work/exposure-run1

Build each stage from its own spec, starting from the previous stage's code. Do not open a later stage's spec until the stage before it is complete, and do not change a stage folder once the next spec is open. Keep every seat busy within the current stage.

Specs: /data/darkfactory/run1/starfield-buildathon-2026/challenges/exposure/spec/stage-1.md to stage-4.md
Each stage also has its own simulator, /data/darkfactory/run1/starfield-buildathon-2026/challenges/exposure/test/world_N.py, and score function test/held.py; like the spec, world_N.py is stage N's material and is opened only when stage N starts.
Folder layout in the result repository: stage-1/, stage-2/, stage-3/, stage-4/.
Read each spec only when its stage starts and build what it asks. Keep earlier stages unchanged. Each service needs its own Dockerfile, RUN.md and source.

Checks: from the working folder, with its .venv activated, `python -m harness run --track exposure --repo <result repository> --stage N --out /data/darkfactory/run1/band-work/checks/<new name>`. The graded mode adds `--mode isolated`. The shipped checks are a small part of the graded ones; the rest are written in the spec.

Save wall-clock time: run independent work in parallel, such as reviewing while checks run. Avoid repeating work another seat has already verified. Run one check at a time, since parallel checks overload the machine and time out.
```

## Design choices and reasons

Lead sent the same numbered requirements to builder and examiner so the examiner could start before seeing the implementation. The examiner committed its first suite at `0f5ee32` before reading Stage 1 RUN.md. Gate used clean checkouts to test the revision named in the handoff. It compared the suites on deliberately altered copies to find gaps in the tests. The seats reserved Docker time to avoid competing timing runs. Lead opened each new specification after closing the previous folder.

### Timeline

Times run from the first lead specification read to the close message, in UTC on December 16 and 17, 2026.

| Stage | Read | Close | Product | Verdict |
|---|---|---|---|---|
| 1 | Dec 16 23:16:23.020 | Dec 16 23:39:17.840 | 09a4835 | be3a90a |
| 2 | Dec 16 23:39:19.277 | Dec 17 00:02:56.100 | b0f0b12 | 55a8f57 |
| 3 | Dec 17 00:02:57.858 | Dec 17 00:50:03.953 | cf5c857 | ad6f33c |
| 4 | Dec 17 00:50:05.624 | Dec 17 04:02:38.994 | 3f5d6fa | 4c6ddc5 |

## What failed and what changed

### Mandate history (practice)

- **v0.** The first toy practice stopped on a provider quota error (HTTP 429) before the lead produced work.
- **v1.** The operator requested four rules on evidence, references, reproducing failures and independent review. The next toy practice stalled on a shell deletion that required approval. Stage 3 stayed open.
- **v2.** Seats avoided shell deletions and approval waits. Lead checked silent assignments and reassigned work. In the first Exposure practice, the gate rejected eight attempts on its own inputs. The six-hour limit arrived with Stage 3 open.
- **v3.** Gate separated failures under the stated load from risks on extra inputs. After ninety minutes lead requests a verdict on blocking findings and closes a revision once none remain.

### Changes during the submitted run

The builder added the readiness status field in `5d0b250` after the original harness rejected the response on `2e222fe`. In Stage 2 gate reported a presentation risk on `3a61e3e`. At 375 × 667 the loading notice began at y=715. The patch put it at y=600.5 and kept a nine-digit risk on one line at widths 320 and 850, where it had taken two. Builder committed the patch as `b0f0b12` (room events `06b87e01` and `1049dbc9`).

Gate rejected three Stage 4 revisions. Search [room.json](room.json) for the event prefixes below.

| Rejected | Failure | Fix | Repeat |
|---|---|---|---|
| d6f7516 | Largest shared seed 672, day 150. A plan timed out at 1,001.55 ms (6cf16433). | 7c8af41 skipped unaffordable moves and changed SQLite writes. | Gate measured 162.98 ms on the same plan (9d688283). |
| 7c8af41 | Largest standard seed 168, day 30. Scan 3557 took 1,023.14 ms, including 1,020.35 ms in save (e8d8b6e7). | a48bc8f moved automatic checkpoints off ordinary writes to journal replacement. | Under tracing the same save took 32.47 ms before and 0.74 ms after (521e8acd). The original delay did not recur in the trace. |
| a48bc8f | With 180,000 exposures, 42 of 50 simultaneous distinct-day summaries exceeded one second. Peak time was 1,797.52 ms. Corrected summaries peaked at 1,107.82 ms (bf056fa4). | 3f5d6fa shared unchanged history rows and reused matching reads until a mutation. | Gate measured peaks of 243.77 and 251.95 ms respectively (955b897e) and accepted the revision (b02a6e16). |

## Measured costs and time

The owner dispatch arrived at 23:16:15.277 UTC on December 16. Lead finished at 04:03:01.811 UTC on December 17, after 4 h 46 m 47 s rounded. [Usage](usage.json) covers full provider sessions, including bookkeeping through 04:03:17.150 UTC.

| Seat | Uncached input | Cache write | Cache read | Output |
|---|---:|---:|---:|---:|
| lead | 1,282 | 549,576 | 85,861,864 | 183,071 |
| builder | 899,374 | 0 | 127,296,786 | 154,405 |
| examiner | 912 | 880,557 | 73,246,457 | 388,405 |
| gate | 853,802 | 0 | 111,624,685 | 137,044 |
| Total tokens | 1,755,370 | 1,430,133 | 398,029,792 | 862,925 |

The organizer's `harness.usage.review` at `eaa253c` estimates $50.41 for Claude alone and lists gpt-6.3-astra as unpriced.

## How the factory catches a bad result

Gate tested single changes in scratch copies. The examiner caught these changes that the shipped checks missed.

| Stage | Examiner | Shipped | Changes missed by shipped checks |
|---|---:|---:|---|
| [1](verdicts/stage-1.md) | 5/5 | 2/5 | Give severity 90 a 30-day deadline, mark equality overdue, disable replay lookup |
| [2](verdicts/stage-2.md) | 5/5 | 3/5 | Put Wren numbers before letters, reverse Heron b and rc |
| [3](verdicts/stage-3.md) | 6/6 | 4/6 | Omit the root itself, stop traversal after one hop |

For Stage 2 the gate recorded hashes for the examiner's uncommitted snapshot. The examiner committed the suite after close. Lead limited Stage 4 review to blockers after ninety minutes. Gate deferred the final mutation comparison. The examiner called for a restart with a full write-ahead log. Gate recovered all 194 acknowledged writes under the dense load. The examiner corrected a wrapper process ID and replaced an identical-state import test with an import into an empty service at `ec9558c`.

### Measured results

The observer ran these commands on the frozen folders. The measurement scripts are private run records. The organizer command runs from the challenge checkout.

```sh
python -m harness run --track exposure --repo ../band-work/exposure-run1 --all --mode isolated --out ../band-work/checks/exp-run1-final-all
bash measure-all.sh
bash measure-quarter-retry.sh 3 baseline none "$work/cutoff/stage-3" 7 standard
python /scripts/native-import.py import "http://$current:8080" "/bench/candidate-native-991.json" --load-limit 6
```

The isolated harness claimed all four stages. Stage 4 passed 32/32 shipped checks with no seed argument. The observer paired the default service and `POLICY=baseline` over HTTP in separate containers with two CPUs and 3 GiB each.

| Stage | Public 90-day inputs | First-attempt mean |
|---|---|---:|
| 1 | Seeds 7, 11, 23 | 53.07 |
| 2 | Seeds 7, 11, 23 | 58.53 |
| 3 | Seed 7, standard, shared, staggered | 53.67 |
| 4 | Seed 7, same profiles plus interrupted | 69.30 |

Weighting stages by stage number gives 60.83 on these public samples. Stage 3 standard seed 7 timed out on POST /releases before day 1 and counted as zero. The repeat passed both audits and scored 69.4. The first attempt remains in the mean.

Stage 4 imported its own largest standard seed 991 export (180 days) in 6.855 s. The response was HTTP 204 and the journal digest matched. One-minute host load was 5.90 before and 5.74 after.

### Disclosures and limits

The demo video uses ElevenLabs synthetic narration and was edited after the run.

BAND supplied 45,519 bytes of briefing to lead and 44,756 to examiner, including their mandates. Claude used `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, strict MCP configuration and disallowed `mcp__claude_ai_Slack`, `mcp__claude_ai_Make`, `mcp__claude_ai_higgsfield` and `mcp__claude_ai_Claude_Docs`. The offered servers were jam and jam_tasks.

Claude listed 16 native skills. The logs show no call loading them.

```text
claude-api, claude-approvals, code-review, dataviz, eval-builder,
fewer-permission-prompts, init, keybindings-help, loop, plugin-authoring,
run, schedule, security-review, simplify, update-config, workflow-authoring
```

Codex plugins were off. The account's system skill directory contains create-statusline, imagegen, match-settings-to-the-task, openai-docs, review-agent, skill-creator and skill-installer. Neither Codex session recorded an explicit skill listing.

Before dispatch the operator moved the old Claude memory directory aside, including MEMORY.md and an examiner timing note. Neither Claude seat had a project memory directory at dispatch. Codex had no saved outputs. The dispatch was the only human message. The observer read room, permission, process, repository and resource state. No human approved a request or changed the work. Lead restarted examiner and gate during Stage 4.

The Stage 3 timeout remains unexplained. The public sample excludes held inputs. The final Stage 4 review left some profiles and browser states unchecked. The write-ahead log can grow between replacements. The restart tests covered process termination. Host power loss remains untested.
