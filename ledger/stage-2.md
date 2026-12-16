# Stage 2 requirement ledger

Source: `starfield-buildathon-2026/challenges/exposure/spec/stage-2.md` (read in full by the lead).
Folder: `stage-2/`, started as a copy of the closed `stage-1/` at 09a4835 (no `.git` inside). `stage-1/` is frozen.
Simulator for this stage: `challenges/exposure/test/world_2.py`; score: `test/held.py`; shipped sample `test/stage_2/test_sample.py`.
`S2` = stage-2 spec, `§n` = stage-1 spec section. Stage-1 ledger `ledger/stage-1.md` R1–R78 still applies in full, with "package" read as "package in its ecosystem" and "same version" as defined in R109. stage-2/ is graded against suites 1 and 2.

## A. Ecosystems
- R101. Every package belongs to an ecosystem: `plain`, `wren`, `heron`, `crane`. A package is (ecosystem, name): `wren libz` and `crane libz` are distinct, each with its own releases and advisories; a deployment may run both.
- R102. A release, an advisory and each entry of a scan's `packages` may carry `"ecosystem"`; absent → `plain`; any other value (incl. null, wrong type) → `422 validation_failed`.
- R103. Every record naming a package carries `ecosystem` beside it: release, advisory, deployment `packages` entries, exposure, plan upgrade, yank answer.
- R104. A deployment's `packages` are ordered by ecosystem name, then package name (plain string compare).
- R105. `GET /exposures` accepts optional `ecosystem` filter (only that ecosystem's exposures; still ordered deployment_id, advisory_id; combines with deployment_id/limit/after). Any other value → 422.

## B. Versions
- R106. Where a version is expected (release, range bounds, scan, yank), text that is not a version of the package's ecosystem, or is longer than 64 characters → 422. Range bounds are in the advisory's ecosystem.
- R107. `plain`: as §3 (R18/R19).
- R108. A **number** is a non-negative decimal integer, ≤ 9 digits, no leading zero (`0` allowed). Strings compare character by character.
- R109. Two versions are **the same version** when neither is older than the other, even if written differently. Every comparison rule and every rule about a released version uses this: e.g. releasing heron `2.0` then `2.0.0` → `409 already_released`; a scan of `2.0.0` matches released `2.0` (not `unknown_release`); a range's `introduced` must be strictly older than `fixed` under the ecosystem order.
- R110. Records keep version text as the request that gave it wrote it: release as released; ranges as published; deployment `packages` and exposure `version` as the latest scan wrote them; upgrade as the plan wrote it (lead choice: plans write the release's released spelling; the starting policy must, R140).
- R111. `wren` syntax: `MAJOR.MINOR.PATCH` (numbers) [`-` pre-release] [`+` build]; pre-release and build are ≥1 dot-separated identifiers of `[0-9A-Za-z-]+`; a pre-release identifier of only digits must be a number (no leading zero). Build identifiers have no such restriction.
- R112. `wren` order: (1) M.M.P numerically; (2) no pre-release is newer than with pre-release; (3) pre-release identifiers left to right at first difference: numeric vs numeric as numbers, alphanumeric vs alphanumeric as strings, and a numeric identifier is NEWER than an alphanumeric one (S2 text; the reverse of common practice — build to S2); a shorter pre-release that is a prefix of a longer one is older; (4) build metadata ignored (so `1.0.0+a` and `1.0.0+b` are the same version).
- R113. `heron` syntax: optional `<number>!` epoch; release of 1–5 numbers joined by dots; at most one suffix: `a<number>`, `b<number>`, `rc<number>`, `.post<number>`, `.dev<number>`; nothing else after.
- R114. `heron` order: (1) epoch (absent = 0); (2) release component-wise, shorter padded with zeros (`2.0` = `2.0.0`); (3) suffix kind: `.dev` < `a` < `b` < `rc` < none < `.post`; (4) same kind by number.
- R115. `crane` syntax: optional `<number>:` epoch; upstream starts with a digit; upstream and revision are ≥1 of `[0-9A-Za-z.+~]`; digit runs ≤ 9 digits, leading zeros allowed; optional `-<revision>`; no revision = revision `0`; no epoch = epoch 0 (so `1.02` = `0:1.2-0`).
- R116. `crane` order: epoch, then upstream, then revision. Each part split left to right into alternating runs (non-digit run, possibly empty; digit run, possibly empty; …). Digit runs compare as numbers (empty = 0). Non-digit runs compare char by char with `~` < end-of-run < letters < `.` < `+`; letters compare as strings. (e.g. `1.0~rc1` < `1.0` < `1.0a` < `1.0.1` < `1.0+x`; `1.02` = `1.2`; `1.2` = `1.2-0`.)

## C. Plans
- R117. Upgrades of one `wren`/`heron`/`crane` package to the same version share one slot across any number of deployments; each `plain` upgrade takes its own slot. (Example: heron libz→2.0 on d1,d2,d3 = 1 slot; heron libz→2.1 on d4 = 2nd; crane libz→2.0 = 3rd.)
- R118. Rule 3 now: a plan's upgrades take at most `slots` slots; still ≤ 1 upgrade per deployment and package; still only in-window deployments, packages run, released (not yanked, R123) versions newer than run, and not frozen (R127).
- R119. Rule 4 now: a plan takes fewer than `slots` slots only when no further rule-3 upgrade would close an open exposure.

## D. Yanks
- R120. `POST /yanks` (feed) body `{ecosystem?, package, version, day}` → `200 {"yank": {"ecosystem","package","version" (as it was released),"day"}}`.
- R121. Version not released (under same-version, R109) → `409 unknown_release`; already yanked → `409 already_yanked`. Invalid version text → 422.
- R122. Requires `Idempotency-Key` as §12 (all R68–R73 apply). Carries `day`: stale_time and highest-day rules apply (R15/R16). Other callers → 403.
- R123. From the yank on, no plan upgrades to the yanked release.
- R124. A scan may still report a yanked release (not `unknown_release`).

## E. Freezes
- R125. `POST /freezes` (team for own deployments, ops) body `{deployment_id, from, until, day}` → `201 {"freeze": {...same four fields}}`. `from` and `until` are integer days; `from` ≥ `day`, `until` ≥ `from`, else 422. Feed/scanner → 403.
- R126. Unknown deployment, or another team's to a team → `404 not_found`. Requires `Idempotency-Key` (§12, keys per caller incl. each team); stale_time applies.
- R127. A deployment is frozen every day from `from` to `until` inclusive of each of its freezes; on such a day a plan has no upgrade of it, whatever its windows.

## F. State takeover
- R128. `POST /_test/import` also accepts a document exported by the stage-1 service (stage-1/ at 09a4835): every package in it is `plain`; the quarter continues where the export left it; a response completed before the export is replayed exactly as it was (original status and stage-1 body, without ecosystem fields); new reads of the imported state show `plain`.
- R129. Stage-2 export/import round-trips all new state (ecosystems, yanks, freezes). A document produced by neither service → 422, nothing changes.

## G. Dashboard (also graded for App quality: coherent, presentation-ready, responsive, clear states)
- R130. `GET /dashboard` serves an HTML page for ops, no token needed, served by the service itself, loads nothing from any other host (no CDN fonts/scripts).
- R131. `data-testid="dashboard-token"` text input for the ops token; `dashboard-open` button reads the fleet with that token and shows it; `dashboard-refresh` button re-reads, keeping token and ecosystem filter.
- R132. `dashboard-error` visible with a message when the token is not the ops token (incl. a team/feed token, empty, unknown); no part of the fleet shown with it; absent or hidden otherwise (also hidden after a later successful open).
- R133. `summary-day`, `summary-open-exposures`, `summary-overdue`, `summary-exploited-open`, `summary-risk`: the five `GET /summary` fields, each as a plain decimal integer (no separators/units).
- R134. `exposures-ecosystem`: `select` with exactly five options, values `""` (every ecosystem: the page omits the `ecosystem` query parameter, since `?ecosystem=` is 422 under R105), `plain`, `wren`, `heron`, `crane`; choosing one shows the matching exposures.
- R135. `exposures` container whose children are exposure rows: the first 50 exposures of `GET /exposures` in the chosen ecosystem, in that order.
- R136. Row `exposure-{deployment_id}/{advisory_id}`; cells `…-package` (`"heron libz"`), `…-version` (exposure version), `…-due` (fix_by plain integer), `…-state` (`exploited` if exploited, else `overdue` if overdue, else `open`).
- R137. Before `dashboard-open` succeeds, no `summary-*` or `exposure-*` element is visible.
- R138. (App quality, lead) Clear loading, empty (no exposures) and error states; responsive layout at phone and desktop widths; readable without external assets.

## H. Starting policy (scored zero mark)
- R139. §14 with every package in its ecosystem, ecosystem version order, slots counted per R117, no frozen deployment on the plan's day, no yanked release.
- R140. The version an upgrade moves to is the oldest that closes the exposure and keeps the plan within `slots` slots; an exposure no such version closes is passed over and the walk goes to the end of the list. The upgrade names the release as released.
- R141. Scoring goal: lower quarter loss than R139/R140 on `world_2.py` quarters (held.quarter_score); never break a rule; every request < 1 s, except `POST /_test/reset` and `POST /_test/import` < 10 s (R12).

## Lead decisions on open points
- D3. R112(3): built exactly as S2 states (numeric newer than alphanumeric), even though published version schemes do the reverse; the spec outranks references.
- D4. `/freezes` validation of `from ≥ day` and `until ≥ from` is a body check (422), before stale_time; unknown deployment_id in the body is a state check (404) after stale_time, as for `/tokens` team_id.
- D5. Dashboard calls the service's own JSON API from the browser with the entered token (same origin); no server-side token storage.
