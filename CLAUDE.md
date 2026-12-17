# CLAUDE.md

**Read `HANDOFF.md` before writing code.** It is the source of truth for scope, stack, formulas and milestones. Where it says **DECISION NEEDED**, ask the owner; where it says **ASSUMPTION**, make it a config value and label it in the UI.

## Commands

Python (3.15.3, regular GIL build, managed by `uv`):

```sh
uv sync                      # install / update env from uv.lock
uv run pytest                # tests  (--cov for coverage)
uv run ruff check . && uv run ruff format .
uv run mypy                  # strict
uv run python jobs/nightly.py
uv run pre-commit install    # once per clone
```

Frontend (`web/`, Node 22):

```sh
npm ci && npm run dev
npm run lint && npm run typecheck && npm test && npm run build
```

## Conventions

- All model constants live in `config/model.yaml`, loaded through `transit.settings` (pydantic, `extra="forbid"`). Never hard-code a modeling constant in code. Never change a default without proposing it in the PR.
- Secrets come from env vars (`.env` locally, see `.env.example`). Never commit `.env` or keys.
- Never call agency APIs from tests or CI; use recorded fixtures in `tests/fixtures/` with their recording date.
- Storage access goes through the repo interface in `transit.storage` so DuckDB → Postgres (M6) stays local.
- Times are America/Chicago; GTFS service-day times can exceed 24:00. Coordinates are `[lon, lat]` in API output.
- Conventional commits (`feat:`, `fix:`, `chore:`, `test:`, `docs:`), small steps, one PR per milestone (branch `m<N>-<slug>`; work outside a milestone uses `<type>-<slug>`, e.g. `feat-add-changelog`).
- **Every PR adds its own `CHANGELOG.md` entry**, in the same PR, at the top of the list:
  - Heading: `## YYYY-MM-DD: <short title> ([#N](<PR URL>))`. The date is the day the PR is opened (America/Chicago).
  - Body: one paragraph, 3–5 sentences: what changed and why, in plain language. No bullet lists.
  - The PR number is unknown until the PR exists: write the heading without it, then add the link in a follow-up commit right after `gh pr create`.
  - If a PR's scope changes before merge, update its entry.
- **No `§` and no references to `HANDOFF.md`** in code, comments, docstrings, config or docs (`HANDOFF.md` will be removed). Describe the rule or value itself instead of citing a section. PR descriptions may mention `HANDOFF.md` while it is still in the repository, without `§` (write "section 6.3").
- CI must stay green: ruff, mypy, pytest, and web lint/typecheck/tests/build. Coverage gate (≥ 80% on `scoring/`, `optimize/`, `impact/`) is added when those packages get code (M3).
- `web/` pins TypeScript 6.0.x because `typescript-eslint` does not yet support TS 7; bump when it does.
