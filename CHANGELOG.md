# Changelog

One entry per pull request, newest first. Each entry is a single paragraph of 3–5 sentences
saying what the PR changed and why. The date is the day the PR was opened (America/Chicago).

## 2026-12-18: Build transfer hubs and label rail direction relative to the Loop ([#8](https://github.com/TylerMcb1/transit-connector/pull/8))

Groups every stop into a transfer hub using the agreed rules: rail stations seed first, each
stop joins the nearest seed within 200 m of it, every stop is in exactly one hub, and a hub holds
only one stop per route and direction. Rail seeds are ranked by how many other rail stations are
within 200 m, then by how many bus stops are, then by how busy they are, so Monroe (Red), with
Monroe (Blue) and Adams/Wabash both in range, anchors one hub for all three, and CTA and Metra
stations side by side, like Davis and Evanston, share a hub too. Each rail route and direction at
a station is also labelled inbound or outbound by whether its trains move toward the Loop, since
GTFS direction codes don't say which way is downtown. On the real feeds this builds 11,899 hubs
from 24,760 stops, 536 of them shared between agencies.

## 2026-12-17: Add stop and distance model for hubs ([#7](https://github.com/TylerMcb1/transit-connector/pull/7))

Starts the hubs milestone with the two building blocks hub clustering will need. A new stop model
merges rail platforms into stations and records which routes and directions serve each stop, and
distances are measured in meters on a map projection, not in raw degrees, which would overstate
east-west gaps by about a third. Walk time uses the existing speed, detour and platform-penalty
settings. The hub radius is now a single fixed 200 m for every hub (it was 400 m bus and 800 m
rail), and `HANDOFF.md` records the new hub rules and moves variable hub size to the optimizer
milestone.

## 2026-12-16: Archive feeds to R2 and generate SOURCES.md ([#6](https://github.com/TylerMcb1/transit-connector/pull/6))

Finishes the static ingest milestone. When the R2 settings are all present, each downloaded feed
zip is now also uploaded to the bucket under `gtfs/{agency}/{date}.zip`; with none set, the local
archive is used as before, and a `--no-upload` flag skips it. Every run also rewrites
`data/SOURCES.md`, listing each loaded feed with its URL, retrieval date, checksum and license.
Tests use a fake S3 client, so no credentials or network are needed.

## 2026-12-16: Add static Metra GTFS feed ([#5](https://github.com/TylerMcb1/transit-connector/pull/5))

Adds Metra's commuter rail schedule to the ingest pipeline, alongside CTA and Pace. The schedule
downloads without a key, and the loader needed no changes. Metra formats its files differently
(a space after every comma, Windows line endings, no final newline), so a hand-written fixture in
that format and a test now guard against regressions. The feed loads 11 lines, 3,852 trips and
69,913 stop times.

## 2026-12-16: Add static Pace GTFS feed ([#4](https://github.com/TylerMcb1/transit-connector/pull/4))

Adds Pace's suburban bus schedule to the ingest pipeline, alongside CTA. Pace posts its feed
under a link that changes every month, so a feed source can now point at Pace's data page and
pick up the current download link from it, as long as the link stays on Pace's own site. The
feed loads with no other changes: 134 bus routes, 14,291 trips and 734,857 stop times. This PR
also adds a writing rule to `CLAUDE.md` about citing planning documents, and applies it to the
files it touches.

## 2026-12-15: Add a changelog ([#3](https://github.com/TylerMcb1/transit-connector/pull/3))

Adds `CHANGELOG.md` with an entry for every pull request merged so far, so the project's history
can be read without digging through PRs. Adds a rule to `CLAUDE.md` that every new PR includes
its own changelog entry, and a matching checkbox to the PR template. No code or data changes.

## 2026-12-15: Add static CTA GTFS feed support ([#2](https://github.com/TylerMcb1/transit-connector/pull/2))

Adds the first data pipeline: it downloads CTA's public schedule feed, archives the zip by date,
and loads it into DuckDB, covering both 'L' and bus (3.16 million stop times in under a second).
All agencies share one set of `gtfs_*` tables keyed by `agency_key`, and stop times are stored
as seconds after the start of the service day so trips after midnight stay in order. A reload
replaces the agency's data in one transaction, so a failed load leaves the previous feed in
place. The database is reached only through a small storage interface, so the planned move to
Postgres in M6 stays contained.

## 2026-12-14: Repository setup, M0 ([#1](https://github.com/TylerMcb1/transit-connector/pull/1))

Sets up the project: Python 3.15.3 managed with `uv` (every dependency has a ready-made 3.15
build), plus ruff, strict mypy, pytest and pre-commit hooks. Adds `config/model.yaml` holding
every modeling default, loaded and validated through typed settings, with tests
that keep the priority order intact. Scaffolds the React + TypeScript frontend and adds GitHub
Actions CI, which runs separate Python and web jobs on every pull request. Also adds the PR
template, `.env.example`, `README.md` and `CLAUDE.md`.
