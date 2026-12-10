# Freeze record

`PLAN-frozen.md` is `PLAN.md` as committed at tag `plan-frozen-2026-12-09` of the (private) paper repository:

- commit 3155275a13801f085247c04249891f197a8bc7d4
- committed 2026-12-09T05:40:39+02:00
- message: Freeze PLAN.md: TR_STEP = 3 from the npm smoke timing
- SHA-256 of PLAN-frozen.md: a5bb8a5a75993c18ce49609ab08105316aac30ca61fb39e21a721bf573b7d187

Amendment R1 (end of `PLAN.md`) was committed and tagged `plan-R1-2026-12-10` before any R1 computation ran:

- commit 1e68c8613afc32f7a47b6ce518be2b10b67935da
- committed 2026-12-10T09:52:52+02:00
- message: Amendment R1 revised after second-model review: exhaustive decision table, simulated screen power, exact AR(1) likelihood, bootstrap Cox, field accounting; dispositions recorded
- SHA-256 of PLAN.md at that tag: 17166dccb49db862b734c6172bd42b7f3ad0d36a3bbe0cc8d11ba14e3779b3bb

All commits touching the plan after the freeze:

- 1e68c86 2026-12-10T09:52:52+02:00 Amendment R1 revised after second-model review: exhaustive decision table, simulated screen power, exact AR(1) likelihood, bootstrap Cox, field accounting; dispositions recorded
- 01d8e77 2026-12-10T09:44:37+02:00 R1 draft amendment (untagged), burst sources checked, Codex review of R1 saved; stage 1 state
- dacaeca 2026-12-09T05:56:39+02:00 PLAN amendment (exploratory burst diagnostic + s2xb); results.py RQ3 core() refactor (output identical), expl_no_burst

Amendment R2 (end of `PLAN.md`, heading "Amendment R2") and its cell ledger were committed and tagged
`plan-R2-2026-12-10` in the paper repository before any R2 computation ran:

- commit 9011e1aa1f0610779239b0ddea1ebf8c47146497
- committed 2026-12-10T22:33:42+02:00
- message: R2 stage 1 (part 4): six ledger additions decided by A1/A2 (F17, F15n, F15o, F18, F9m, F19), quotes verified, measures and adapters; plan freeze
- SHA-256 of PLAN.md at that tag: d56bb7ff50c2269ca4c33ce22774cb74fec3eb51d2b594ca798dc3fdb66089e8
- `analysis/code/r2_claims.json` (the ledger) is rebuilt identically (up to line endings) from
  `sources/decan2019/claims_v4.md` by `python analysis/code/build_r2_claims.py`; no data is read.

Commits touching the plan between the R1 and R2 tags (all 2026-12-10, after the R1 results; R2 is exploratory):

- 9011e1a 22:33:42 six ledger additions decided by A1/A2; plan freeze
- 58ca00d 22:27:26 Codex round 2 fully applied, ledger rebuilt, blind mapping compared, R2 code with unit tests
- f681460 21:52:23 amendment revised after two Codex rounds, cell ledger, blind claim mapping
- 1f03bc0 21:43:39 amendment R2 drafted (not tagged), Codex review of the draft

Unlike the earlier tags, the tag `plan-R2-2026-12-10` is pushed to this public repository and archived at Software Heritage
(save code now); the archive's visit date is the independent date of the R2 plan.

The R1 and earlier dates above come from the author's own repository, not from an independent registry.

The R2 analysis code was frozen and tagged `code-R2-2026-12-11` in the paper repository before the R2 run (code frozen
before the R2 run; after three rounds of second-model code review, all unit, fixture and frozen byte tests passing):

- commit b5b5be4aa631c20e9c00e33556141812435775ad
- committed 2026-12-11T00:28:59+02:00
- `analysis/code` in this repository at tag `code-R2-2026-12-11` is that tree (`git archive code-R2-2026-12-11 analysis/code`)
- the tag is pushed here and archived at Software Heritage (save code now) together with `plan-R2-2026-12-10`
