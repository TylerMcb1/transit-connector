# Chicagoland Transit Connection Analyzer

How well do CTA ('L' and bus), Metra and Pace connect with each other, and how much better could they connect if schedules were re-timed?

This project scores every transfer hub in the region with a **Transfer Quality Index (TQI, 0–10)**, optimizes route timetable offsets to improve connections (especially *between* agencies), and estimates the resulting ridership, CO2 and fare-revenue impact.

> **Status:** early development (milestone M0: repository setup). Demo link and screenshots will appear here.
>
> Results are **estimates of possible improvements**, not claims about what any agency should do. This project is not affiliated with or endorsed by CTA, Metra, Pace, RTA or NITA.

## Planned features

- **Live mode:** real-time positions of CTA 'L' and Metra trains, with each hub colored by its baseline TQI.
- **Optimized mode:** a simulation of all three networks on optimized timetables, with a time-of-day clock and baseline → optimized TQI per hub.
- **Impact panel:** estimated additional transit trips (low / central / high), CO2 avoided and added fare revenue by agency, with every assumption listed.

## Stack

Python 3.15 (uv, pandas, gtfs-kit, DuckDB → Postgres/PostGIS, FastAPI) · React + TypeScript (Vite) + Mapbox GL JS · GitHub Actions · Railway · Cloudflare R2 + Pages.

## Run locally

Requirements: [uv](https://docs.astral.sh/uv/) and Node 22.

```sh
uv sync                     # installs Python 3.15.3 and dependencies
cp .env.example .env        # fill in keys as needed
uv run pytest

cd web
npm ci
npm run dev
```

Build the transfer hubs from the CTA, Metra and Pace schedules (downloads each feed, then builds,
stores and checks the hubs):

```sh
uv run python -m transit.ingest.gtfs --agency cta --no-upload
uv run python -m transit.ingest.gtfs --agency metra --no-upload
uv run python -m transit.ingest.gtfs --agency pace --no-upload
uv run python -m transit.hubs build                 # writes data/hubs.geojson
uv run python -m transit.hubs spot-check --notes    # the 8 known hubs, e.g. Union Station, O'Hare
```

## Data sources

Schedules and realtime data from CTA, Metra and Pace; ridership from the City of Chicago data portal, Metra and RTAMS; demographics from the US Census (ACS, LODES); fares and trip lengths from the FTA National Transit Database. A full list with retrieval dates and licenses will be generated in `data/SOURCES.md`.
