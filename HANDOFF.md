# Chicagoland Transit Connection Analyzer — Handoff for Claude Code

Prepared: 2026-12-14 (revision 2: new priority order, commute-direction weighting, sourced elasticities, agency ridership pulls, car-replacement assumption). Owner: the repository owner (portfolio project).

Read this whole file before writing code. It is the source of truth for scope, stack, architecture, formulas and milestones. Where it says **DECISION NEEDED**, stop and ask the owner instead of guessing. Where it says **ASSUMPTION**, implement it as a config value, label it in the UI, and never present it as a measured fact.

---

## 1. What we are building

A public web app that shows how well CTA ('L' + bus), Metra and Pace connect with each other, and how much better they could connect with re-timed schedules.

Two map modes:

1. **Live mode.** Real-time positions of every CTA 'L' train and Metra train, refreshed every 30 seconds. Every transfer hub shows its **Transfer Quality Index (TQI, 0.0–10.0)** under today's published schedules ("baseline").
2. **Optimized mode.** A simulation of all three networks running on our optimized timetables. Vehicles move along their routes according to the optimized schedule. Each hub shows its optimized TQI next to the baseline TQI. The user drags a clock control to any time of day (00:00–27:59, GTFS service day) and sees the simulated network and transfer quality at that moment.

Plus an impact panel: estimated additional transit trips, CO2 avoided, and added fare revenue per agency (CTA, Metra, Pace) from the optimized schedules.

**The point of the project is to improve connections across the whole regional network, especially between agencies.** Cross-network transfers are never down-weighted relative to in-network transfers. The optimizer's priorities are, in order: ridership potential, closeness to the Loop, mode pair (train→train first), time of day, then existing ridership, plus a commute-direction adjustment (§6.4).

The deliverable is a portfolio piece: a live URL, a clean public GitHub repo with tests and CI, and a short write-up. Results are **estimates of possible improvements**, not claims about what agencies should do. The UI must say so.

---

## 2. Tech stack (decided)

| Layer | Choice | Notes |
| --- | --- | --- |
| Language | Python 3.15.3 | Released; see python.org. Use `uv` for env + lockfile. See §2.1 compatibility check. |
| GTFS parsing | pandas + gtfs-kit | Static GTFS for all three agencies. |
| Realtime decoding | `gtfs-realtime-bindings` (protobuf) | CTA and Metra GTFS-Realtime. |
| Database | DuckDB first, then PostgreSQL + PostGIS (Neon) | Migration happens in milestone M6. Keep a thin data-access layer so the swap is local. |
| API | FastAPI | Single service; also runs the realtime poller (see §4). |
| Frontend / map | React + TypeScript (Vite) + Mapbox GL JS via `react-map-gl` | deck.gl allowed for vehicle and hub layers. |
| Testing / quality | pytest, ruff (lint + format), mypy (or pyright), GitHub Actions CI | Frontend: Vitest + ESLint + `tsc --noEmit`. |

### 2.1 Python 3.15 compatibility check (do this first)

Python 3.15.0 shipped Oct 9, 2026, and 3.15.3 is the current maintenance release. Most core packages already publish 3.15 wheels (pandas 3.1.x lists cp315 wheels; duckdb-python 2.0 ships one stable-ABI wheel for 3.12+ and states 3.15 is supported). gtfs-kit pulls in geospatial dependencies (geopandas, shapely, pyproj, possibly others). In M0:

- Run `uv sync` on 3.15.3 on Linux x86-64 (CI) and on the owner's machine.
- If any dependency lacks a 3.15 wheel and fails to build, **stop and report** which package. Fallback is pinning Python 3.14 for that environment. Do not silently downgrade.
- Use the regular (GIL) CPython build, not the free-threaded `3.15t` build.

---

## 3. Hosting, jobs and storage (chosen to fit the budget)

Budget target: **under $25/month total**, ideally under $12.

| Need | Choice | Why | Expected cost |
| --- | --- | --- | --- |
| API + realtime poller (always on) | **Railway**, Hobby plan, one service | $5/month plan includes $5 of usage; billed per second. One small always-on Python process fits. | ~$5–8/month (see §3.1) |
| Postgres + PostGIS (from M6) | **Neon** Free plan | Free plan: 100 CU-hours/project/month, 1 GB storage/project, scale-to-zero after 5 min idle, PostGIS supported via `CREATE EXTENSION postgis`. Upgrading to Launch is a billing change only (no migration). | $0 (Launch fallback: $0.106/CU-hour + $0.35/GB-month, no minimum) |
| Object storage (realtime snapshots, DuckDB file, optimizer outputs) | **Cloudflare R2** | Free tier: 10 GB-month storage, 1M Class A ops, 10M Class B ops per month, free egress. S3-compatible (`boto3`). | $0 |
| Scheduled batch jobs (daily/weekly) | **GitHub Actions** cron (public repo) | Free for public repos. Shortest interval 5 min, runs can be delayed under load, and scheduled workflows auto-disable after 60 days without repo activity. Fine for nightly work, not for 30-second polling. | $0 |
| Frontend hosting | **Cloudflare Pages** (static Vite build) | Free static hosting; same account as R2. (Vercel/Netlify free tiers are acceptable alternatives.) | $0 |
| Map | **Mapbox GL JS** | 50,000 free web map loads/month, then $5.00 per 1,000. | $0 at portfolio traffic |

### 3.1 Cost guardrails (implement these)

- **Never let realtime polling keep Neon awake.** Neon bills compute while awake; a write every 30 s would keep it on 24/7 (~730 h × 0.25 CU ≈ 182 CU-hours/month, over the free 100). Realtime snapshots go to **R2 as Parquet**, not to Postgres. Postgres receives aggregated data from the nightly job only.
- The API serves live vehicle positions from an **in-memory cache**, refreshed by the poller. Hub scores and optimizer outputs are precomputed and cached in memory at startup (reload on a signal or every N hours). Browsing the site should rarely touch the database.
- Railway: run **one replica and one uvicorn worker** (the poller must not run twice). Size: start at 512 MB RAM. Railway's published rates are about $10 per GB-month of memory and $20 per vCPU-month, so 0.5 GB + ~0.1 vCPU average ≈ $7/month. Set a **hard usage limit** in Railway (e.g., $15) and a soft alert at $10.
- Mapbox: use a **public token restricted to the production and localhost URLs**. Never commit secret tokens.
- R2: buffer snapshots in memory and flush every 15 minutes (≈96 PUTs/day), far below the free Class A quota.

Expected monthly total: **≈ $7–10** (Railway) + optional domain (~$1/month amortized).

### 3.2 Environment variables

```
CTA_TRAIN_TRACKER_KEY=      # CTA Developer Center
CTA_GTFS_RT_KEY=            # same key system as Train Tracker; confirm on CTA site
METRA_API_TOKEN=            # Metra developer license form
R2_ACCOUNT_ID= R2_ACCESS_KEY_ID= R2_SECRET_ACCESS_KEY= R2_BUCKET=
DATABASE_URL=               # Neon (from M6); unset = use DuckDB
DUCKDB_PATH=./data/transit.duckdb
APP_ENV=local|prod
VITE_MAPBOX_TOKEN=          # frontend, URL-restricted public token
VITE_API_BASE_URL=
```

Provide `.env.example` with these keys and no values. Secrets live in GitHub Actions secrets, Railway variables and Cloudflare Pages env vars.

---

## 4. Architecture

```
                 GitHub Actions (nightly, 04:17 CT)
   ┌───────────────────────────────────────────────────────────┐
   │ 1. download static GTFS (CTA, Metra, Pace) + ridership     │
   │ 2. build hubs, baseline TQI, optimizer run, simulations    │
   │ 3. aggregate yesterday's realtime Parquet from R2          │
   │ 4. write: DuckDB file → R2  (M1–M5)  |  Neon (M6+)         │
   │ 5. write: precomputed JSON/Parquet artifacts → R2          │
   └───────────────────────────────────────────────────────────┘
                              │ artifacts
                              ▼
   Railway: FastAPI service (1 replica, 1 worker)
   ┌───────────────────────────────────────────────────────────┐
   │ startup: load artifacts from R2 into memory                │
   │ asyncio task: poll CTA + Metra realtime every 30 s         │
   │   → in-memory latest positions                             │
   │   → buffer → Parquet → R2 every 15 min                     │
   │ REST endpoints (see §8)                                    │
   └───────────────────────────────────────────────────────────┘
                              │ JSON
                              ▼
   Cloudflare Pages: React + Mapbox GL JS (live / optimized modes)
```

Rules:

- **The browser never calls agency APIs directly.** All agency data goes through our API (this is also a Metra license requirement: data must be redistributed through the licensee's own host).
- The poller handles failures per source: one failing feed must not stop the others; log and keep the last good snapshot with its timestamp; the UI shows "data as of HH:MM:SS" and a stale badge if older than 2 minutes.
- Use exponential backoff on HTTP errors; respect each agency's rate limits (§5).

---

## 5. Data sources

### 5.1 Schedules (static GTFS)

| Agency | Source | Key? |
| --- | --- | --- |
| CTA | https://transitchicago.com/developers/gtfs | No |
| Metra | https://schedules.metrarail.com/gtfs/schedule.zip (zip download; the old gtfsapi.metrarail.com host no longer responds; docs: https://legacy.metra.com/metra-gtfs-api) | No |
| Pace | https://pacebus.com/route-timetable-data-services (zip download) | No |

Backups and archives: Transitland (https://www.transit.land) and Mobility Database (https://mobilitydatabase.org). Archive every downloaded zip to R2 under `gtfs/{agency}/{YYYY-MM-DD}.zip`.

### 5.2 Realtime (live mode)

| Source | Use | Notes |
| --- | --- | --- |
| CTA GTFS-Realtime (beta), https://transitdata.transitchicago.com/ | 'L' vehicle positions, trip updates | Key passed as `?key=`. Prefer this for uniform protobuf parsing. |
| CTA Train Tracker Locations API (`ttpositions`), docs: https://www.transitchicago.com/developers/traintracker/ | Fallback for 'L' positions | Default limit 50,000 transactions/day. At 30 s polling: 2,880 calls/day per request. If one call per route is needed (8 routes), that is 23,040/day, still under the limit. Confirm multi-route syntax in the docs. |
| Metra GTFS-Realtime, host `gtfspublic.metrarr.com` | Train positions, trip updates | Returns 401 without a token (checked 2026-12-15), so `METRA_API_TOKEN` is needed here. Transitland lists auth as `api_token` query param. Confirm exact endpoint paths in Metra docs. |
| Pace | Not in live mode for v1 | Pace live data availability via GTFS-RT is unconfirmed; schedule-only. |

Buses are not shown as live vehicles in v1 (scope: "Metra/L cars"). CTA buses and Pace still count in transfer scoring from schedules.

### 5.3 Existing ridership (pull from the agencies' own publications)

Use agency-published numbers wherever they exist. Pull them programmatically in `ingest/ridership.py`; never hand-type numbers.

| Data | Publisher and source | How to pull | Use |
| --- | --- | --- | --- |
| CTA 'L' station entries, daily, 2001→present | CTA via City of Chicago data portal, dataset `5neh-572f` (https://data.cityofchicago.org/d/5neh-572f) | Socrata SODA API: `https://data.cityofchicago.org/resource/5neh-572f.json` with `$where`, `$limit`, `$offset`; send an optional Socrata app token header to avoid throttling. Use the trailing 12 months, weekday averages. | Station ridership (priority 5) |
| CTA 'L' station entries, monthly day-type averages | CTA, dataset `t2rn-p8d7` | SODA, same pattern | Cross-check, seasonality |
| CTA bus ridership by route, daily | CTA, dataset `jyb9-n7fm` (https://data.cityofchicago.org/d/jyb9-n7fm) | SODA | Route ridership (priority 5) and demand proxy |
| CTA monthly and annual ridership reports | CTA PDFs, e.g. https://www.transitchicago.com/assets/1/6/Monthly_Ridership_2025-8.pdf and `2024_Annual_Ridership_Report.pdf` (confirm the latest file names on transitchicago.com) | Download + parse tables with `pdfplumber`; store the source file | Cross-platform transfer totals, validation of portal pulls |
| Metra ridership | Metra monthly ridership memos and annual statistics (metra.com board memos), Metra station-level boarding/alighting counts (https://metra.com/station-level-data) | Download PDFs and parse; record the count year (the latest full station census may be several years old) | Station ridership (priority 5); line totals for scaling |
| Metra ridership (structured) | Metra data published through RTA's RTAMS (https://rtams.org/ridership/metra), incl. line × time of day | CSV downloads | Time-of-day shape for Metra |
| Pace route ridership | Pace data published through RTAMS (https://rtams.org/dataset/pace-ridership): daily average by route, month and day type | CSV downloads | Route ridership (priority 5) |
| Interagency transfer volumes | CTA "CTA Moves the Suburbs" handout (Sep 2023–Aug 2024) lists top CTA↔Pace and CTA↔Metra transfer points with counts; NITA/RTA Service Coordination Memo (July 2026) used Ventra tap data (Sep–Oct 2025) | Hand-transcribe the published top-location counts into `data/calibration/transfer_counts.csv` with citation; **request** route-pair Ventra transfer volumes from NITA (see §14) | Calibrate the transfer-demand proxy (§6.6) |
| Residents and jobs near stops | US Census ACS 5-year (block-group population) via Census API; LEHD LODES (jobs by block) | API / CSV | Ridership potential (priority 1) |
| Fares, trips, passenger miles per agency | FTA National Transit Database (https://www.transit.dot.gov/ntd/ntd-data) | CSV | Average fare per trip, average trip length |
| Regional travel patterns (optional, for direction/time calibration) | CMAP My Daily Travel survey, Phase One public dataset (Sep 2024–Jun 2025) (https://cmap.illinois.gov/data/transportation/travel-survey) | Public-use download | Calibrate commute-direction and time-of-day factors |

Agency ridership is measured differently (CTA rail counts station entries; CTA bus and Pace count boardings; Metra counts ticket-based trips and periodic station surveys). Normalize **within each agency** (percentile rank) before combining. Record the measurement type for every number.

Write a `data/SOURCES.md` that lists every dataset, URL, retrieval date, measurement type and license, generated automatically by the ingest job.

---

## 6. Core definitions and formulas

All constants below live in `config/model.yaml`, are loaded via a typed settings object (pydantic), and are shown on an "Assumptions" page in the UI.

### 6.1 Transfer hubs

- **Service window.** Hubs, Loop directions and route pairs read only trips that run in one window of service days, the same for every agency: `service_window.days` days (default 7) from `service_window.start`, or by default from the first Monday on or after the newest feed date. A trip runs on a day if `calendar.txt` serves that weekday within its dates, plus dates added and minus dates removed in `calendar_dates.txt`. A feed can carry two schedules at once (CTA's Dec 17, 2026 feed holds the timetable ending Dec 19 and the one starting Dec 20), so counting every trip in the file would mix them. Departures count each trip once per day it runs in the window. Without a configured start, holiday weeks are skipped (`service_window.skip_holiday_weeks`, default true): the window moves forward a week at a time while any feed adds or removes service on a date in it (`calendar_dates.txt`), because a holiday week (Christmas, when CTA runs a Sunday schedule and Metra runs separate holiday timetables) would skew per-day scoring and the optimizer. Coverage is checked day by day: every agency must run trips on each day of the window that falls on a day of the week it serves anywhere in its feed, except dates its `calendar_dates.txt` changes on purpose. A feed's first and last service dates are not enough, because a feed can end its regular service and add one later date, leaving weeks with no trips between. If a feed fails the check, the build stops with an error instead of silently leaving that agency out.
- There are two kinds of hub. A **transfer hub** is a cluster of stops from one or more routes within walking distance of a **seed stop**. An **in-station hub** holds every line at one rail station (below). The transfer hub radius depends on the seed: `rail_hub_radius_m = 400` for a hub seeded by a rail station and `bus_hub_radius_m = 200` for a hub seeded by a bus stop (both **ASSUMPTION**), measured from the seed to each member stop. The goal is to optimize transfers that already exist, not to create new ones by rewarding long walks, so the radii stay short (the NITA/RTA coordination study used 800 m for rail and 400 m for bus). Radii that vary hub by hub are deferred to M4.
- **Line stops.** The unit that joins a transfer hub is a **line stop**: one line (a route, both directions) at one stop. A stop's lines usually share a transfer hub, but they can be split: at Adams/Wabash the Green Line joins the Jackson (Blue) hub, where Harold Washington Library already brings Brown, Orange, Purple and Pink, while Adams/Wabash's other lines go to the Van Buren St. hub. Both directions of a line at one stop always stay together.
- **In-station hubs.** Every rail station served by two or more lines also gets an in-station hub holding all of its lines (hub id `station:` + the station key), so rail lines that share a station are always in one hub, however the transfer hubs split them. A line stop is therefore in exactly one transfer hub and, if its station has two or more lines, in that station's in-station hub too: Adams/Wabash's Green Line is in the Jackson (Blue) transfer hub and in the Adams/Wabash in-station hub, and Wilson's Red and Purple share the Wilson in-station hub even though Wilson's Purple Line is in the Lawrence transfer hub. Single-line stations get none (the only change there is a reversal, which is not a transfer), and bus stops get none. The walk inside a station has distance 0, so its walk time is `platform_penalty_s`. **Each same-station transfer is counted once** (owner's decision): a pair of lines at the same rail station is counted only by the station's in-station hub, never by a transfer hub, even one that holds both lines at that station (Clark/Lake is whole in both). Pairs of routes at one bus stop are counted by the transfer hub, since bus stops have no in-station hub. Route pairs (§6.2) are built from these counted pairs.
- **Building transfer hubs** (owner's rules, revision 3):
  1. **Seeds.** Rail stations seed first, ranked by (a) most rail line stops within `rail_hub_radius_m`, then (b) most bus line stops within `rail_hub_radius_m`, then (c) busiest. A station served by five lines counts five and a bus stop served by two routes counts two; the candidate's own lines are not counted. Counts are taken over all stops before any hub is formed. A seed brings every line of its stop that is not yet in a hub. A rail station within `rail_hub_radius_m` of a higher-ranked rail seed does not seed in that round; its lines join hubs like any other line stop, so a CTA station and the Metra station beside it (e.g., Davis and Evanston (Davis St.), 105 m apart) form one hub. Stops with lines no seed takes then seed further hubs (rail stations first, then bus stops, busiest first), so bus-only hubs exist. "Busiest" = most scheduled stop events in the feed.
  2. **Assignment.** Each line stop not in a hub joins the nearest seed within that seed's radius. The radius is always measured from the seed, never from a member that joined later, so a hub cannot grow by chaining.
  3. **One hub per line stop.** Every line stop belongs to exactly one hub; a stop whose lines are split appears in each of those hubs with only its lines there.
  4. **One stop per route-direction per hub.** Two stops served by the same route in the same direction cannot be in the same hub; if both qualify, keep the one closer to the seed, and the other line stop tries its next-nearest seed. Opposite directions of the same route may both be in a hub, since each bus direction has its own stop.
- **Stops and stations.** A rail station's platform stops (GTFS child stops with a `parent_station` that a rail route serves) are merged into one stop, served by every line using any of its platforms. Bus bays that a feed files under a rail station (CTA does this at Jefferson Park Transit Center and 95th/Dan Ryan) stay separate bus stops, so a station carries only rail lines. Bus stops stay one per side of the street. A stop counts as rail if a route with `route_type` 1 or 2 serves it. Stops with no scheduled service are ignored.
- **Distance.** Project lat/lon to **EPSG:26916 (UTM 16N)** and use the straight-line distance formula on the projected coordinates, in meters (error under 0.1% at hub scale). Do not apply the distance formula to raw degrees: at Chicago's latitude a degree of longitude is about 83.0 km and a degree of latitude about 111.1 km, which would overstate east-west distances by about a third. In PostGIS, use `geography` + `ST_DWithin(a, b, meters)`.
- Walk time between two stops: `walk_s = distance_m / walk_speed_mps × detour_factor`, defaults `walk_speed_mps = 1.2`, `detour_factor = 1.3`, plus `platform_penalty_s` (default 60 s for any transfer involving a rail platform). **ASSUMPTION**.
- **Route pairs.** A route pair is a transfer at one hub from route-direction r1 (the rider arrives on it) at stop A to route-direction r2 on a different line (the rider leaves on it) at stop B. Pairs come from each hub's counted pairs, so a same-station pair comes only from the in-station hub, and changing direction on the same route is never a pair. Keep a pair only if riders can get off r1 at A on at least one trip (a stop event that is not the first stop of its trip and whose `drop_off_type` is not 1) and get on r2 at B on at least one trip (not the last stop of its trip, `pickup_type` not 1). Feeds rarely mark trip ends (CTA marks no pickup at 359 of 55,492 last stops, Pace at none), so the stop's position in the trip decides; this stops a rider "boarding" a Red Line train that ends at Howard. Walk time uses the formula above with the distance from A to B; a same-station pair walks 0 m and pays only `platform_penalty_s`.
- Record for every route pair: `in_network` vs `cross_network` (for reporting only; **no weight difference**), the Loop direction of each rail end (below), and the **mode pair**: `train→train`, `bus→train`, `train→bus`, `bus→bus`. "Train" = CTA 'L' or Metra; "bus" = CTA bus or Pace.
- Record the **direction relative to the Loop** for each rail route-direction at the hub: `inbound` if the train's next stops get closer to the Loop reference point (Clark/Lake, 41.8857, −87.6309), `outbound` if farther. Compute from stop sequences; do not rely on GTFS `direction_id` meaning. CTA's Loop lines (Brown, Orange, Pink, Purple, Yellow) publish each round trip under a single `direction_id`, so at most of their stations one route-direction runs both inbound and outbound; record both, and split their transfer events by the movement of each trip, not by `direction_id`. At the reference point itself (Clark/Lake) every train is outbound.
- **Outputs.** `uv run python -m transit.hubs build` builds the hubs and route pairs from the local database, replaces the stored build in the `hubs`, `hub_members`, `hub_member_services` and `route_pairs` tables (with the service window in `hub_builds`), and writes `data/hubs.geojson`: one point per hub at its seed stop, `[lon, lat]`, with its members, lines and route-pair count as properties.
- **Spot checks.** `config/hub_spot_checks.yaml` lists the 8 known places and what each one's transfer hub must hold: the rail stations that must share it or must not, lines, agencies and mode pairs. `uv run python -m transit.hubs spot-check` runs them on the local database. CI runs the same checks on rows recorded from the real feeds within 1,600 m of each place (`tests/fixtures/hub_spot_check`), because CI never downloads feeds; at 800 m the recorded Clark/Lake hub already differs from the full build. What the checks record:
  - **Union Station** (to fix in M4, below): its hub is seeded by Ogilvie, 395 m away, and reaches Clinton (Green/Pink), 791 m from Union Station, while the Union Station Transit Center bus bays, about 150 m from the station, fall in the Clinton (Blue) hub. The model therefore has no transfer between Union Station and the CTA buses at its own bus bays.
  - **O'Hare** (owner's decision: keep separate): the CTA Blue Line terminal and Metra's O'Hare Transfer station (with the Pace bays at the Multi-Modal Facility) stay in separate hubs, 2,748 m apart. The transfer between them runs on the airport people mover, which is in no feed and takes more than 10 minutes, so it cannot be scored like the walking transfers the model rates. The CTA O'Hare station is a hub on its own with no transfers.
  - **Rosemont** (owner's decision: keep separate): Metra's Rosemont station is 1,455 m from CTA Rosemont, too far to be a transfer, so it stays its own hub; CTA Rosemont shares a hub with the Pace bus terminal.

### 6.2 Transfer events and effective wait

For each hub, service day and pair of (arriving route-direction r1, departing route-direction r2), with r1 ≠ r2:

1. For each arrival of r1 at time `t_arr`, the earliest feasible departure of r2 is the first `t_dep ≥ t_arr + walk_s + min_buffer_s` (default `min_buffer_s = 60`).
2. `effective_wait = t_dep − (t_arr + walk_s)`, in minutes. A tight connection that is "missed" automatically rolls to the next departure, so missed connections show up as long waits.
3. Ignore pairs that are pure reversals (same route, opposite direction) and pairs where r2 is a strictly worse duplicate of a route the rider is already on (same next stops). Document the rule in code.
4. Cap at `max_wait_min = 60` (anything longer scores 0).

### 6.3 Transfer score (per event, 0–10)

Piecewise-linear in effective wait `w` (minutes). **ASSUMPTION**, tune later:

| w (min) | score |
| --- | --- |
| 2 ≤ w ≤ 5 | 10.0 (ideal: enough to walk, not long to wait) |
| 0 ≤ w < 2 | 10 → 7 linearly as w → 0 (risky, little slack) |
| 5 < w ≤ 10 | 10 → 6 |
| 10 < w ≤ 20 | 6 → 2 |
| 20 < w ≤ 60 | 2 → 0 |
| w > 60 | 0 |

Frequent-service adjustment: if r2's headway at that time is ≤ `frequent_headway_min` (default 10), riders do not time connections; score the event with the **expected** wait of half the headway instead of the scheduled one. This stops the optimizer from wasting effort on routes where timing does not matter.

### 6.4 Priority weights (owner's ordering, revision 2)

The goal is to maximize ridership across the whole region, with the most attention on connections **between** agencies. In-network and cross-network transfers carry the same weight; there is no penalty for crossing agencies.

Priorities, in order:

1. **Ridership potential**: more residents and jobs within walking distance of the hub
2. **Proximity to the Loop/downtown**
3. **Mode pair**: train→train (CTA or Metra) > bus→train > train→bus > bus→bus
4. **Time of day**: AM peak 07:00–09:00 and PM peak 16:00–18:00 highest; daytime 06:00–20:00 high; all other times lower
5. **Existing ridership** at the hub's stations and routes

Plus a **commute-direction modifier** (not ranked; smaller than every priority factor): buses cover neighborhoods better than rail, so riders typically take a bus to the train when heading into the city and the train to a bus when heading home.

Every factor applies per **transfer event** (hub × route pair × arrival time), so it enters the optimizer objective directly (§7.3). Factor ranges shrink in priority order so earlier priorities dominate:

```
weight = W_potential × W_downtown × W_mode × W_time × W_ridership × W_flow

W_potential = 0.50 + 1.00 × pct_rank(residents_catchment + jobs_catchment)    0.50–1.50   ratio 3.00
W_downtown  = 0.60 + 0.80 × (1 − min(dist_to_loop_km, D) / D)                0.60–1.40   ratio 2.33
W_mode      = train→train 1.00 | bus→train 0.85 | train→bus 0.70 | bus→bus 0.55  ratio 1.82
W_time      = peak 1.00 | daytime 0.80 | other 0.60                          ratio 1.67
W_ridership = 0.80 + 0.40 × pct_rank(hub_ridership)                          0.80–1.20   ratio 1.50
W_flow      = 1.15 if commute-aligned else 1.00                              ratio 1.15
```

Definitions:

- `pct_rank` = percentile rank (0–1) across all hubs.
- **Catchment** for ridership potential: 800 m around rail stations, 400 m around bus-only hubs (the NITA/RTA catchments, independent of the hub radius in §6.1). Residents from ACS block groups and jobs from LODES, apportioned by area overlap.
- **Loop distance**: from the hub centroid to Clark/Lake (41.8857, −87.6309). `D` default 30 km.
- **Time of day** uses the arrival time of the first leg (`t_arr`). Peak: 07:00–09:00 and 16:00–18:00. Daytime: 06:00–20:00 outside peak. Other: everything else, including after-midnight service (GTFS times ≥ 24:00). Weekday weights by default; Saturday and Sunday use the daytime/other factors only (no peak), configurable.
- **Existing ridership**: each agency's numbers are percentile-ranked within that agency first (§5.3), then the hub value is the maximum of its members' ranks (so one busy station makes the hub busy, regardless of how many quiet stops are nearby).
- **Commute alignment** (`W_flow = 1.15`):
  - `bus→train` where the train is **inbound** (heading toward the Loop), or
  - `train→bus` where the train is **outbound** (arriving from the Loop direction, rider heading home).
  - Everything else, including train→train and bus→bus, is 1.00.
  - "Train" includes Metra as well as CTA, because Pace→Metra and Metra→Pace commute trips follow the same pattern. **DECISION NEEDED**: confirm, or restrict to CTA rail as originally described.
  - The modifier is direction-based, not clock-based, so reverse commutes still count; time of day is handled by `W_time`.
  - With these defaults, a boosted train→bus pair (0.70 × 1.15 = 0.805) still ranks below an unboosted bus→train pair (0.85), so the mode-pair order holds. If the owner wants direction to override mode order, raise `W_flow` above 1.22.
- All factor values live in `config/model.yaml`. A unit test asserts that factor range ratios are strictly decreasing in priority order (3.00 > 2.33 > 1.82 > 1.67 > 1.50 > 1.15) so a config edit cannot silently reorder the priorities.
- Keep the optional `priority_mode: lexicographic` (optimize priority 1 first, then priority 2 within `epsilon` of the best priority-1 objective, and so on) for comparison. Multiplicative stays the default.
- Later calibration (optional): fit `W_time` and `W_flow` to the CMAP My Daily Travel survey (trip start times, direction relative to downtown, mode sequence) and to Ventra transfer volumes if NITA shares them.

### 6.5 Transfer Quality Index (TQI, 0.0–10.0)

- **Hub TQI** (for a time window, default the hour around the selected clock time; also an all-day value) = weighted mean of event scores at the hub, weights = route-pair demand proxy (below).
- **Network TQI** = weighted mean of hub TQIs, hub weight = `weight` from §6.4 × hub demand proxy.
- Show one decimal. Baseline TQI appears in both modes; optimized TQI only in optimized mode, with the change (e.g., "6.2 → 7.4").
- Demand proxy for a route pair at a hub: `sqrt(boardings_r1 × boardings_r2)` at that hub, normalized, then scaled so hub totals match the published transfer counts where available (§5.3 calibration file). **ASSUMPTION**: route-pair transfer counts are not public.
- Also report the **NITA benchmark metric**: share of arriving trips with a connection inside the 3–15 minute window, by hub, period and day type. The NITA/RTA study found 45% of over 140,000 scheduled opportunities fell in that window. Showing the same metric (baseline and optimized) lets readers compare our results with the official study. Note in the UI that our hub set is larger than the study's 60+ locations, so the percentages are comparable in method, not identical in scope.

### 6.6 Ridership impact model (existing + new riders)

Two outputs:

- **Existing ridership** at each hub and route pair, from agency data (§5.3). Shown as-is, labeled with source and measurement type.
- **Estimated new ridership**: additional linked transit trips per weekday caused by shorter transfer waits.

Steps:

1. **Affected riders per route pair and period**, `T_pair`: transfer volume between r1 and r2 at the hub. Use calibrated proxies (§6.5): `sqrt(boardings_r1 × boardings_r2)` scaled so hub totals match published transfer counts where they exist (e.g., CTA reports 298,400 CTA↔Pace transfers at Rosemont over Sep 2023–Aug 2024). Where no count exists, scale to `transfer_share = 0.40` of hub ridership (about 30% of US transit trips involve one transfer and about 10% involve two or more, per APTA as cited in Transport Reviews). Split across periods using each agency's time-of-day ridership shape (RTAMS for Metra; GTFS trip counts as fallback).
2. **Generalized journey time** for the pair and period, baseline `GJT_b` and optimized `GJT_o`, in weighted minutes. The elasticity applies to the whole trip a transferring rider makes, not to the transfer wait alone: a wait elasticity applied to one wait overstates the effect, because the rider's other waiting and riding time do not change.

   ```
   GJT = wait_weight(r1) × initial_wait + ivt_1 + walk_weight × walk_min
       + wait_weight(r2) × transfer_wait + ivt_2 + interchange_penalty_min
   ```

   - `initial_wait`: the wait to board r1, `min(headway_r1 / 2, initial_wait_cap_min)`; riders time their arrival for infrequent service (`initial_wait_cap_min = 10`, **ASSUMPTION**).
   - `ivt_1`, `ivt_2`: minutes on board r1 before the hub and r2 after it. Each is the agency's and mode's average trip length (NTD passenger miles ÷ unlinked trips), limited to how far the route actually runs before the hub (r1) or after it (r2), divided by the route's scheduled average speed in that period (GTFS).
   - `walk_min`: the pair's walk time (§6.1) in minutes.
   - `transfer_wait`: the expected transfer wait from §6.2–6.3, with the frequent-service half-headway rule: `w_b` on the baseline schedule, `w_o` on the optimized one.
   - Weights: `wait_weight` 1.6 for a bus and 1.2 for a train (Balcombe et al. 2004); `walk_weight = 1.6` (**ASSUMPTION**, to be sourced); `interchange_penalty_min = 5` (**ASSUMPTION**, to be sourced) for changing vehicles, net of the walk and wait already counted. Balcombe's 21 and 37 minute interchange penalties include walk and wait, so they cannot be used here directly.
   - Offsets change when the schedule is optimized, but headways and running times do not, so only the transfer wait differs: `GJT_o = GJT_b − wait_weight(r2) × (w_b − w_o)`.
3. **Elasticity of demand with respect to generalized journey time**, `ε`. Constant-elasticity (arc) form:

   ```
   Δtrips_pair = T_pair × ((GJT_o / GJT_b) ^ ε − 1)
   ```

   Cap each pair's change at `+30%` of `T_pair` (config) as a safeguard; with the whole trip in the ratio it should rarely bind. Example: a bus-to-bus transfer with a 10-minute headway on r1 (5-minute initial wait), 15 and 10 minutes on board, a 2-minute walk and a transfer wait cut from 10 to 5 minutes has `GJT_b = 57.2` and `GJT_o = 49.2` (ratio 0.86), so the central case gives +9.6%. Applying the old wait-only formula to the same change (ratio 0.5, ε = −0.64) gave +56%, capped at +30%.
4. Sum over pairs and periods for hub, agency and network totals.
5. Always report **low / central / high**, never a single number:

| Case | ε | Source (confirm the figure and page before M9) |
| --- | --- | --- |
| Low | −0.40 | Lower end of urban-bus in-vehicle-time elasticities (−0.4 to −0.6) in Balcombe et al. 2004, TRL593. A journey-time elasticity is at least as large in magnitude as the in-vehicle-time one, so this is a conservative bound |
| Central | −0.61 | Average generalized-journey-time elasticity from revealed-preference smartcard data on over 25 million journeys in Greater London (*Transportation*, 2021, https://doi.org/10.1007/s11116-021-10186-4; confirm authors) |
| High | −0.81 | Mean rail generalized-journey-time elasticity across 427 UK public transport journey-time elasticities from 69 studies (Wardman 2012) |

Bus evidence on journey-time elasticities is thin (RAND/SYSTRA review for the UK Department for Transport), and all three values are from UK data; check US evidence (TCRP 95, chapter 9) in the M3 exploration step. Report `GJT_b − GJT_o` per rider as "perceived minutes saved".

Cross-checks to show on the Assumptions page (not used in the formula):

- Headway elasticity averages about 0.5, with larger effects where service is infrequent (Redelmeier & El-Geneidy 2024, *Transportation Research Record*, as summarized by Litman/VTPI). Since expected wait for frequent service is half the headway, this is consistent with the central case.
- Litman/VTPI recommends ridership-to-service elasticities of 0.5–0.7 short term and 0.7–1.1 long term. Label our results as **short-run** estimates.
- Balcombe et al. value waiting time at about 1.6× in-vehicle time for bus and 1.2× for rail (used as the GJT wait weights above), and put the average interchange penalty (walk + wait included) at about 21 in-vehicle minutes for bus trips and 37 for rail trips.

Elasticity sources to cite in `docs/METHODS.md` and on the Assumptions page:

- Wardman, M. (2012). "Review and meta-analysis of U.K. time elasticities of travel demand." *Transportation* 39, 465–490. Updated in Wardman, M. (2022), "Meta-analysis of British time-related demand elasticity evidence: An update," *Transportation Research Part A* 157, 198–214 (https://econpapers.repec.org/RePEc:eee:transa:v:157:y:2022:i:c:p:198-214); check its tables for bus values.
- Generalized-journey-time elasticity from London smartcard data, *Transportation* (2021), https://doi.org/10.1007/s11116-021-10186-4.
- RAND Europe / SYSTRA (2019). *Bus fare and journey time elasticities and diversion factors for all modes*, for the UK Department for Transport. https://www.rand.org/pubs/research_reports/RR2367.html
- Balcombe, R. (ed.) et al. (2004). *The demand for public transport: a practical guide*. TRL Report TRL593. Free PDF: https://discovery-pp.ucl.ac.uk/1349/1/2004_42.pdf
- Paulley, N. et al. (2006). "The demand for public transport: The effects of fares, quality of service, income and car ownership." *Transport Policy* 13(4), 295–306. https://doi.org/10.1016/j.tranpol.2005.12.004 (open copy: https://eprints.whiterose.ac.uk/2034/)
- Litman, T. *Transit Price Elasticities and Cross-Elasticities* (VTPI, updated 2020) https://www.vtpi.org/tranelas.pdf and *Understanding Transport Demands and Elasticities* (VTPI, 2026 update) https://www.vtpi.org/elasticities.pdf
- Redelmeier, P. & El-Geneidy, A. (2024). "If You Cut It Will They Ride? A Longitudinal Examination of the Elasticity of Public Transport Ridership in the Post-Pandemic Era." *Transportation Research Record*. Preprint: https://tram.mcgill.ca/Research/Publications/STM_Elasticity_COVID.pdf
- Evans, J.E. (2004). *Traveler Response to Transportation System Changes, Chapter 9: Transit Scheduling and Frequency*. TCRP Report 95. https://doi.org/10.17226/23433 (PDF: https://onlinepubs.trb.org/onlinepubs/tcrp/tcrp_rpt_95c9.pdf). Read it for US frequency and timed-transfer case studies; extract any values used, with page numbers.
- "On Ridership and Frequency" (arXiv:2002.02493; Portland, Miami, Minneapolis/St. Paul and Atlanta passenger counts, 2012–2018) https://arxiv.org/abs/2002.02493. Confirm authors and publication venue when citing. Finds elasticity falls as prior frequency rises; supports the frequent-service rule in §6.3.

Before M9, Claude Code must open each source, confirm the exact figure and page used, and record it in `docs/METHODS.md`. If a figure cannot be confirmed, mark it unverified in the UI.

### 6.7 Carbon metric

```
CO2_avoided_kg_per_day = Δtrips × car_replacement_share × avg_trip_miles[agency] × car_g_co2_per_mile / 1000
```

- `car_g_co2_per_mile = 400` (EPA: a typical passenger vehicle emits about 400 g CO2 per mile; https://www.epa.gov/greenvehicles/greenhouse-gas-emissions-typical-passenger-vehicle).
- `avg_trip_miles[agency]` = NTD passenger miles ÷ unlinked trips, per agency/mode.
- `car_replacement_share = 1.0`. **Owner decision:** every additional transit trip is assumed to replace a car trip of the same length. The live map and the impact panel must show this sentence next to every CO2 figure:

  > "Assumes every additional transit trip replaces a car trip of the same length. Some new riders would otherwise walk, bike or not travel, so actual savings would be lower."

  Keep the share as a config value so a sourced share (e.g., from CMAP My Daily Travel) can be dropped in later without code changes.
- Marginal transit emissions are treated as **zero** because re-timing schedules adds no vehicle miles. State this in the UI. If a future version adds service, this assumption breaks.
- Also show per-trip: "each additional transit trip that replaces a car trip avoids ≈ X kg CO2" using the agency's average trip length.
- Display annualized values with the weekday-to-annual factor in config (default 300).

### 6.8 Fare revenue metric

```
added_revenue_per_day[agency] = Δtrips[agency] × avg_fare_per_trip[agency]
```

- `avg_fare_per_trip` = NTD fare revenue ÷ unlinked passenger trips, per agency (reflects passes, discounts and free rides; do not use the full single-ride fare).
- Attribute each new linked trip to the agency of its first boarding for the headline number; also show a version split by boardings. Avoid double counting: a transfer within a free/discounted transfer window may not produce a second fare.
- Note in the UI: fares are frozen under the NITA Act until at least July 1, 2027; NITA (Northern Illinois Transit Authority) now sets regional fares.
- Label clearly: "estimated added fare revenue available for reinvestment", not profit.

---

## 7. Optimizer

### 7.1 Decision variables

For each (route, direction, service period), an integer **offset** δ in minutes applied to every trip in that period, preserving headways and running times:

| Agency/mode | Default bounds | Why |
| --- | --- | --- |
| CTA 'L' | ±5 | |
| CTA bus | ±5 | |
| Pace | ±5 | |
| Metra | ±2, and `fixed: true` per line in config | Metra shares track with freight railroads on several lines; treat as low-flexibility. |

Service periods (config-driven): AM (06:00–09:30, contains the 07:00–09:00 peak), midday (09:30–15:30), PM (15:30–19:00, contains the 16:00–18:00 peak), evening (19:00–24:00), early/late (other). Separate offsets per period let AM and PM favor opposite commute directions (§7.3). At each period boundary, the gap between the last trip of one period and the first trip of the next must be at least 50% of the smaller of the two headways (no bunching or doubled gaps).

### 7.2 Constraints (v1, simplified, document as such)

- Headways and run times unchanged within a period.
- First and last trips stay within ±δ of the published span.
- Terminal layover ≥ `min_layover_min` (default 5) where block data exists; if GTFS lacks `block_id`, skip and flag the route.
- No change to number of trips (no added service, no added vehicles).

### 7.3 Objective

Maximize the priority-weighted, demand-weighted transfer quality across all three systems:

```
maximize  Σ_hubs Σ_route pairs Σ_events  weight(e) × demand(e) × event_score(e)

weight(e) = W_potential(hub) × W_downtown(hub) × W_mode(pair)
          × W_time(t_arr) × W_ridership(hub) × W_flow(pair, direction)     (§6.4)
demand(e) = T_pair for the event's period / number of events in that period  (§6.6)
```

- Cross-network and in-network events are weighted identically.
- `W_time` is evaluated per event, so the optimizer pushes hardest on 07:00–09:00 and 16:00–18:00 connections and still improves the 06:00–20:00 day.
- Because offsets are per service period (§7.1), the AM-peak offsets can favor inbound bus→train connections while PM-peak offsets favor outbound train→bus connections on the same routes.
- Report alongside the objective: network TQI, NITA-style % in 3–15 min window, and central Δtrips. If the objective improves but central Δtrips falls, log a warning (the weights and the ridership model disagree) and surface it in the run report.

### 7.4 Solver plan

1. **M4a: coordinate descent / local search.** Iterate over routes ordered by total weight; for each route, try all δ in bounds and keep the best; repeat until no improvement. Add simulated annealing restarts if stuck. Deterministic seed.
2. **M4b (stretch): OR-Tools CP-SAT** on the top-N hubs for an exact solution on a subproblem; compare with M4a.
3. Runtime target: full region nightly in under 20 minutes on a GitHub Actions runner. Cache event tables; recompute only routes whose offset changed.
4. Output: `optimized_offsets.parquet` (route, direction, period, δ), regenerated GTFS-like `stop_times_optimized` for the simulator, and per-hub baseline vs optimized TQI.

Validation: unit tests on toy networks with known optimal offsets (e.g., two routes, one hub, 10-minute headways, known best shift).

---

## 8. API (FastAPI)

All responses JSON, all times in America/Chicago with ISO-8601 offsets, all coordinates `[lon, lat]`.

| Method + path | Returns |
| --- | --- |
| `GET /health` | status, versions, last poll time per source, artifact build date |
| `GET /live/vehicles` | latest CTA 'L' + Metra positions: id, agency, route, lat, lon, bearing, trip_id, delay_s (if known), `as_of` |
| `GET /hubs` | hub list: id, name, location, agencies, routes, baseline TQI (all-day) |
| `GET /hubs/{id}?time=HH:MM&mode=baseline\|optimized` | hub detail: TQI for the window, top 5 best/worst route pairs with waits |
| `GET /network/tqi?mode=...&time=HH:MM` | network TQI and per-hub TQI for the window (for map coloring) |
| `GET /sim/vehicles?time=HH:MM:SS&mode=optimized\|baseline` | simulated vehicle positions at that time (from schedules) |
| `GET /impact` | Δtrips (low/central/high), CO2 avoided, revenue by agency, plus every assumption used |
| `GET /assumptions` | full contents of `config/model.yaml` with descriptions |

Caching: precompute `/sim/vehicles` positions on a 30-second grid for the whole service day per mode (~2,880 frames) and store as compact arrays in R2; the API serves slices. If too large, interpolate on request from precomputed trip shapes (§9.3).

CORS: allow only the Pages domain and localhost. Rate-limit public endpoints lightly (e.g., 60 req/min/IP).

---

## 9. Frontend

### 9.1 Layout

- Full-screen map (Mapbox GL JS, light minimal style; dark style toggle).
- Top bar: mode switch **Live / Optimized**, network TQI badge (baseline; in optimized mode "baseline → optimized"), data freshness indicator.
- Right panel: hub detail on click (TQI, worst/best connections, ridership, agencies).
- Bottom panel: impact summary (trips low/central/high, CO2, revenue by agency) with "Assumptions" link. The car-replacement sentence from §6.7 appears directly under the CO2 figure in **both** live and optimized modes.
- Hub panel also shows existing ridership (with source, year and measurement type) and the hub's priority factors (potential, Loop distance, mode pairs, peak performance), so users can see why the optimizer favored it.

### 9.2 Live mode

- Vehicles as small directional markers colored by line (CTA official line colors; Metra a single neutral color with line label on hover). Animate smoothly between 30-second updates (interpolate from previous to new position over ~2 s; do not invent movement beyond the latest fix).
- Hubs as circles colored by **baseline TQI** on a 0–10 sequential scale, sized by hub ridership weight.
- Poll `/live/vehicles` every 30 s. Pause polling when the tab is hidden.

### 9.3 Optimized mode

- **Clock control:** a circular 24-hour dial (draggable hand) plus a linear scrubber for precision and keyboard access. Range 00:00–27:59 (GTFS service day; label times after midnight as "+1"). Play/pause with speeds 1×, 10×, 60×. Default to the current Chicago time.
- Vehicles: simulated positions from `/sim/vehicles` for both optimized and baseline (toggle "compare" shows baseline ghosts at 30% opacity).
- Hubs colored by optimized TQI for the selected hour; hub tooltip shows "baseline 5.8 → optimized 7.1".
- Simulation method (backend): for time t, active trips are those with first stop ≤ t ≤ last stop; position = interpolate along `shapes.txt` using `shape_dist_traveled` between the bracketing stops (fallback: straight line between stops if no shape distance).
- Banner: "Simulation of hypothetical schedules. Not actual service."

### 9.4 Accessibility and polish

- Keyboard-operable clock, visible focus states, color scales that work for color-blind users (do not rely on red/green alone; show the number).
- Mobile: map + bottom sheet; clock collapses to the linear scrubber.
- Lighthouse performance ≥ 85 on desktop.

---

## 10. Repository layout

```
/
├── HANDOFF.md                 # this file
├── CLAUDE.md                  # short: conventions + "read HANDOFF.md"
├── README.md                  # public-facing: what, demo link, screenshots, how to run
├── pyproject.toml  uv.lock    # Python 3.15.3
├── config/model.yaml          # all assumptions and constants (§6, §7)
├── src/transit/
│   ├── ingest/                # gtfs.py, realtime.py, ridership.py, census.py, ntd.py
│   ├── storage/               # duckdb_repo.py, postgres_repo.py, r2.py, repo.py (interface)
│   ├── hubs/                  # spatial clustering, walk times
│   ├── scoring/               # events, transfer score, TQI, weights
│   ├── optimize/              # local search, (cp_sat.py stretch), constraints
│   ├── simulate/              # positions from schedules
│   ├── impact/                # ridership, co2, revenue
│   ├── api/                   # FastAPI app, routes, poller, cache
│   └── settings.py            # pydantic settings + model.yaml loader
├── jobs/nightly.py            # CLI entry for the GitHub Actions batch
├── tests/                     # unit + integration, fixtures/ with tiny GTFS feeds
├── web/                       # Vite + React + TS frontend
├── data/                      # gitignored local data; SOURCES.md is generated
└── .github/workflows/         # ci.yml, nightly.yml, deploy-web.yml
```

---

## 11. Milestones (build in this order; each ends with a working, tested, committed state)

| # | Milestone | Done when |
| --- | --- | --- |
| M0 | Repo setup | `uv` env on 3.15.3 resolves (§2.1); ruff, mypy, pytest, pre-commit; CI green on an empty test; `.env.example`; CLAUDE.md. |
| M1 | Static ingest | All three GTFS feeds load into DuckDB; archived to R2 locally-configurable; row counts and service-date coverage printed; tests on a fixture feed. |
| M2 | Hubs | Transfer hubs (cross-agency and in-network) and in-station hubs built with walk times; GeoJSON export; spot-check list of 8 known hubs (Union Station, Clark/Lake, Davis/Evanston, Rosemont, Jefferson Park, Museum Campus/11th Street, O'Hare, Midway) passes. |
| M3 | Baseline scoring | Event table, transfer scores, weights, hub and network TQI; ridership + census + NTD ingested; worst-20 report generated. **First portfolio-ready checkpoint** (notebook/Streamlit-free: a static report is fine). |
| M4 | Optimizer | Local search with constraints; toy-network tests prove known optima; full-region run under time budget; optimized TQI and offsets produced. **Variable hub size**: hub radius may differ hub by hub (replacing the fixed 400 m rail / 200 m bus radii of §6.1; the NITA/RTA 800 m rail / 400 m bus values are the natural starting point), with the change in hub membership and TQI reported against the fixed-radius baseline. **Union Station hub**: Union Station must share a hub with the Union Station Transit Center bus bays beside it (about 150 m), which the fixed radii put in the Clinton (Blue) hub, because Ogilvie (395 m away) seeds the hub Union Station joins; the fix (per-hub radius, letting Union Station seed its own hub, or an explicit link) is chosen in M4, and the Union Station spot check then asserts the bus bays are in its hub. O'Hare and Rosemont stay as they are (§6.1). |
| M5 | API + live poller | FastAPI endpoints (§8) from DuckDB/R2 artifacts; poller with backoff and stale handling; Parquet flush to R2; deployed on Railway; cost guardrails set. |
| M6 | Postgres migration | Neon project with PostGIS; repo layer swap via `DATABASE_URL`; parity tests (same TQI from both backends within 1e-9); nightly writes to Neon. |
| M7 | Frontend live mode | Map, vehicles, hubs, hub panel, freshness indicator; deployed to Pages. |
| M8 | Frontend optimized mode | Simulator endpoint, clock dial + scrubber, compare toggle, impact panel, assumptions page. |
| M9 | Polish + write-up | README with screenshots/GIF, architecture diagram, `docs/METHODS.md` explaining formulas and limits, accessibility pass, Lighthouse, cost check after 2 weeks of running. |

Commit in small, reviewable steps with conventional commit messages. Open a PR per milestone.

---

## 12. Testing and quality

- **Unit:** transfer score function (table-driven), effective-wait with missed connections, frequent-service adjustment, weight factor range ratios strictly decreasing in priority order (W_potential > W_downtown > W_mode > W_time > W_ridership > W_flow), mode-pair order preserved after the flow boost, inbound/outbound classification on a toy line, in-network and cross-network events weighted identically, arc-elasticity Δtrips with cap, CO2 (car_replacement_share = 1.0) and revenue formulas, optimizer on toy networks.
- **Data pulls:** SODA client against recorded JSON fixtures (paging, `$where` filters); PDF parsers against committed sample pages from CTA and Metra reports.
- **Property-based (hypothesis):** TQI always within [0, 10]; optimizer never violates bounds; shifting all routes by the same δ leaves cross-route waits unchanged.
- **Integration:** tiny fixture GTFS for three fake agencies → full pipeline → expected hub TQIs.
- **API:** FastAPI TestClient; realtime parsing against recorded protobuf fixtures (no live calls in CI).
- **Frontend:** Vitest for clock math (service-day wraparound, 27:59), component tests for hub panel.
- CI blocks merge on: ruff, mypy, pytest (≥ 80% coverage on `scoring/`, `optimize/`, `impact/`), frontend lint/typecheck/tests.
- Never call agency APIs from CI. Record fixtures once, commit them (small), and note the recording date.

---

## 13. Things not to do

- Do not present estimates as facts. Every derived number links to `/assumptions`.
- Do not poll agencies faster than every 30 s, or from the browser.
- Do not write realtime data to Neon row by row.
- Do not store API keys, tokens or `.env` in git.
- Do not use agency logos or imply endorsement (CTA developer terms restrict brand use). Use plain names and credit data sources in the footer.
- Do not scrape sites that offer an API or download.
- Do not silently change Python version, hosting provider or any default in §6–7; propose changes in the PR description.

---

## 14. Open decisions for the owner

Resolved in revision 2: priority order (§6.4), cross-network treated equally (§6.4), elasticity sources (§6.6), car-replacement share = 1.0 with on-screen statement (§6.7), hub radius fixed at 400 m for hubs seeded by a rail station and 200 m for hubs seeded by a bus stop, with variable hub size planned for M4 (§6.1, §11).

Still open:

1. **Commute-direction scope** (§6.4): apply the flow modifier to Metra as well as CTA rail (default), or CTA rail only?
2. **Direction vs mode order** (§6.4): may a commute-aligned train→bus outrank bus→train? Default: no.
3. **Weekend weights** (§6.4): no peak on Saturday/Sunday (default), or define weekend peaks?
4. **Ventra transfer data request**: email NITA/RTA asking for route-pair transfer volumes (the dataset behind the July 2026 Service Coordination Memo). If granted, replace the proxy in §6.6 step 1. Claude Code should draft the email for the owner; the owner sends it.
5. **Metra flexibility** (§7.1): which lines, if any, can move by ±2 min?
6. **Domain name**: custom domain or default Pages/Railway URLs?
7. **Simulated buses in optimized mode**: show moving buses too (more visual, heavier payload) or only trains + hub scores?

---

## 15. Reference links

- Python 3.15.3 release: https://www.python.org/downloads/release/python-3153/
- CTA Developer Center: https://www.transitchicago.com/developers
- CTA GTFS-Realtime (beta): https://transitdata.transitchicago.com/
- Metra developers: https://metra.com/developers · Metra GTFS API docs: https://legacy.metra.com/metra-gtfs-api
- Pace GTFS: https://pacebus.com/route-timetable-data-services
- NITA service coordination study: https://nita.illinois.gov/blog/2026/08/03/study-lays-groundwork-for-more-coordinated-regional-transit-service-under-nita
- NITA/RTA Service Coordination Memo (July 2026, methods: 3–15 min window, 400 m bus / 800 m rail catchments, Ventra transfer analysis): https://nita.illinois.gov/uploads/files/general/07312026_Chicago-RTA-Service-Coordination-Memo-Final.pdf
- CTA "CTA Moves the Suburbs" transfer counts (Sep 2023–Aug 2024): https://nita.illinois.gov/uploads/files/general/Region/SuburbanSummit/CTA-Moves-the-Suburbs-handout_v9.pdf
- City of Chicago data portal (CTA ridership datasets 5neh-572f, t2rn-p8d7, jyb9-n7fm): https://data.cityofchicago.org
- Metra station-level data: https://metra.com/station-level-data · RTAMS ridership: https://rtams.org/ridership
- CMAP My Daily Travel: https://cmap.illinois.gov/data/transportation/travel-survey
- Elasticity sources: see §6.6 list
- Neon plans: https://neon.com/docs/introduction/plans · PostGIS on Neon: https://neon.com/docs/extensions/postgis
- Railway pricing: https://railway.com/pricing · https://docs.railway.com/pricing/plans
- Cloudflare R2 pricing: https://developers.cloudflare.com/r2/pricing/
- GitHub Actions schedule event: https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows
- Mapbox GL JS pricing: https://docs.mapbox.com/mapbox-gl-js/guides/pricing/
- EPA typical vehicle emissions: https://www.epa.gov/greenvehicles/greenhouse-gas-emissions-typical-passenger-vehicle
- NTD data: https://www.transit.dot.gov/ntd/ntd-data
- RTAMS ridership (Metra, Pace): https://rtams.org/ridership
- PostGIS ST_DWithin: https://postgis.net/docs/ST_DWithin.html
- DuckDB concurrency: https://duckdb.org/docs/stable/connect/concurrency
