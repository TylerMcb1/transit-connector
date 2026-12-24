# Changelog

One entry per pull request, newest first. Each entry is a single paragraph of 3–5 sentences
saying what the PR changed and why. The date is the day the PR was opened (America/Chicago).

## 2026-12-24: Base the ridership impact on whole-trip journey time ([#12](https://github.com/TylerMcb1/transit-connector/pull/12))

The model specification now estimates new trips from the change in a transferring rider's whole
generalized journey time, not from the change in the transfer wait alone. Journey time adds the
weighted wait to board the first route, the time on board both routes, the walk, the weighted
transfer wait and a fixed penalty for changing vehicles; only the transfer wait changes when
schedules are re-timed. Applying a waiting-time elasticity to one wait overstated the effect: in
the worked example, a transfer wait cut from 10 to 5 minutes now gives +9.6% trips in the
central case instead of +56%. The elasticity range is now −0.40 / −0.61 / −0.81, from
journey-time studies to be confirmed before the write-up.

## 2026-12-22: Store and export hubs, and spot-check eight known places ([#11](https://github.com/TylerMcb1/transit-connector/pull/11))

Adds a `python -m transit.hubs` command that builds the hubs and route pairs from the local
database, stores them in DuckDB tables and writes a GeoJSON map file with one point per hub. A
`spot-check` command checks eight places riders know, including Union Station, Clark/Lake,
Davis/Evanston, O'Hare and Midway, against a list of what each hub must hold, such as which
stations share it, its lines and agencies, and its kinds of transfer; all eight pass on the
current feeds. CI runs the same checks on rows recorded from the real feeds within 1,600 m of
each place, since CI never downloads feeds. Union Station's own bus bays fall in a neighboring
hub, which is to be fixed in M4, while the O'Hare Blue Line and Metra stations (linked only by
the airport people mover) and the CTA and Metra Rosemont stations stay in separate hubs by the
owner's decision, since those transfers are too long to score like a walk.

## 2026-12-21: Read one service window from each feed ([#10](https://github.com/TylerMcb1/transit-connector/pull/10))

The hub model now reads only trips that run in one week of service days, the same for every
agency, instead of every trip in each downloaded file. CTA's newest feed carries two timetables
at once, the one that ended Dec 19 and the one that started Dec 20, so counting everything mixed
them: departures for CTA doubled, and route pairs from the old timetable stayed in the results.
By default the week starts on the first Monday on or after the newest feed date and skips
holiday weeks, where any feed adds or removes service on some date, such as Christmas. The start
can be set in the model config, and if an agency runs no trips on a day of the week it normally
serves, the build stops instead of quietly leaving that agency out.

## 2026-12-20: Build route pairs for every hub ([#9](https://github.com/TylerMcb1/transit-connector/pull/9))

Lists every transfer each hub offers: arriving on one route and direction, walking, and leaving on
a different line, built from the hubs' counted pairs so a transfer inside one rail station is
counted once. Each pair records the walk distance and time, whether it stays within one agency
or crosses between agencies, the mode pair (train to train, bus to train and so on), and which
way each train runs relative to the Loop. Pairs that cannot happen are dropped, such as boarding
a train at the station where its trip ends or getting off where it starts; the feeds rarely mark
this, so it comes from each stop's position in its trip. On the real feeds this gives 80,975
route pairs at 3,156 hubs, 12,953 of them between agencies.

## 2026-12-18: Build transfer hubs and label rail direction relative to the Loop ([#8](https://github.com/TylerMcb1/transit-connector/pull/8))

Builds two kinds of hub. Transfer hubs group nearby stops line by line: each line at a stop
joins the nearest seed in range (400 m around a rail station, 200 m around a bus stop), rail
stations seed first, ranked by how many rail lines and then bus lines stop near them, and a hub
holds only one stop per route and direction, so a station's lines can be split. In-station hubs
hold every line at a rail station and are the only place a transfer between two of its lines is
counted, so a transfer inside a station like Adams/Wabash or Wilson is counted exactly once, even
when its lines sit in different transfer hubs. Bus bays that CTA files under a
rail station, as at Jefferson Park, now stay separate bus stops, and each rail route and direction
is labelled inbound or outbound by whether its trains move toward the Loop. On the real feeds
this builds 11,785 transfer hubs from 24,780 stops, 558 of them shared between agencies, plus 27
in-station hubs.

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
