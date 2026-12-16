<!-- Title: conventional commit, e.g. "feat(scoring): add transfer score". Delete sections that don't apply. -->

## Summary

<!-- What and why, in one or two sentences. -->

**Milestone / HANDOFF §:** <!-- e.g. M3, §6.3 -->
**Related issues:** <!-- e.g. Closes #12 -->

- [ ] `CHANGELOG.md` entry added (one paragraph, 3–5 sentences, dated the day this PR was opened)

## Type of change

- [ ] feat
- [ ] fix
- [ ] refactor / perf
- [ ] test / docs / ci / chore
- [ ] Changes model results (TQI, offsets, impact estimates)
- [ ] Breaking (API, artifact, config or storage schema)

## Changes

<!-- Describe the changes in a paragraph: what changed, how it works, trade-offs, and anything
reviewers should look at closely. Bullet points below are optional. -->

## Model and assumptions

<!-- HANDOFF §13: list any changed config/model.yaml default as old → new, with the reason. -->

- [ ] No default changed in `config/model.yaml`, or each change is listed above
- [ ] New constants live in `config/model.yaml`, marked ASSUMPTION where not measured
- [ ] New data sources are pulled programmatically and recorded in `data/SOURCES.md`

## Tests and CI

- [ ] `ruff`, `mypy` and `pytest --cov` pass (≥ 80% on `scoring/`, `optimize/`, `impact/`)
- [ ] `web/`: lint, typecheck, tests and build pass (if changed)
- [ ] New behavior has tests; no agency API calls in tests or CI

<!-- New or updated tests: -->

## Verification

<!-- How you confirmed it works and how a reviewer can repeat it: commands, key output,
before/after numbers (e.g. network TQI, Δtrips, runtime), screenshots for UI changes. -->

## Deployment and rollback

<!-- Delete if not applicable. -->

- [ ] New env vars added to `.env.example` and the right host; no secrets committed
- [ ] Cost guardrails still hold (HANDOFF §3.1)

**Rollback:** <!-- e.g. revert PR and re-run nightly job -->
