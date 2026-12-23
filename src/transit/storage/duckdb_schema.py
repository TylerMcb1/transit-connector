"""DuckDB schema for static GTFS.

One set of tables holds every agency; `agency_key` (cta, metra, pace) is part of every key because
IDs collide across agencies. Only standard GTFS columns are kept; agency-specific extras (e.g. CTA's
`direction`, `schd_trip_id`) are dropped. Times are stored as seconds after service-day midnight
(`*_s`), so values past 24:00:00 stay ordered and comparable.
"""

from __future__ import annotations

from dataclasses import dataclass

AGENCY_KEY = "agency_key VARCHAR NOT NULL"


@dataclass(frozen=True)
class Column:
    name: str
    sql_type: str
    kind: str = "text"  # text | int | float | bool | date | time  (how to cast the raw CSV value)


@dataclass(frozen=True)
class GtfsTable:
    """A GTFS file and the DuckDB table it loads into."""

    file: str  # e.g. "stop_times.txt"
    table: str  # e.g. "gtfs_stop_times"
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...] = ()
    required: bool = False


def _t(name: str) -> Column:
    return Column(name, "VARCHAR")


def _i(name: str) -> Column:
    return Column(name, "INTEGER", "int")


def _f(name: str) -> Column:
    return Column(name, "DOUBLE", "float")


def _b(name: str) -> Column:
    return Column(name, "BOOLEAN", "bool")


def _d(name: str) -> Column:
    return Column(name, "DATE", "date")


def _time(name: str) -> Column:
    """GTFS HH:MM:SS (hours may exceed 23) -> seconds. Source column is `name`, stored as `*_s`."""
    return Column(name, "INTEGER", "time")


GTFS_TABLES: tuple[GtfsTable, ...] = (
    GtfsTable(
        "agency.txt",
        "gtfs_agency",
        (_t("agency_id"), _t("agency_name"), _t("agency_url"), _t("agency_timezone")),
        required=True,
    ),
    GtfsTable(
        "routes.txt",
        "gtfs_routes",
        (
            _t("route_id"),
            _t("agency_id"),
            _t("route_short_name"),
            _t("route_long_name"),
            _i("route_type"),
            _t("route_color"),
            _t("route_text_color"),
        ),
        primary_key=("route_id",),
        required=True,
    ),
    GtfsTable(
        "stops.txt",
        "gtfs_stops",
        (
            _t("stop_id"),
            _t("stop_code"),
            _t("stop_name"),
            _f("stop_lat"),
            _f("stop_lon"),
            _i("location_type"),
            _t("parent_station"),
            _i("wheelchair_boarding"),
        ),
        primary_key=("stop_id",),
        required=True,
    ),
    GtfsTable(
        "trips.txt",
        "gtfs_trips",
        (
            _t("trip_id"),
            _t("route_id"),
            _t("service_id"),
            _t("trip_headsign"),
            _i("direction_id"),
            _t("block_id"),
            _t("shape_id"),
        ),
        primary_key=("trip_id",),
        required=True,
    ),
    GtfsTable(
        "stop_times.txt",
        "gtfs_stop_times",
        (
            _t("trip_id"),
            _time("arrival_time"),
            _time("departure_time"),
            _t("stop_id"),
            _i("stop_sequence"),
            _i("pickup_type"),
            _i("drop_off_type"),
            _f("shape_dist_traveled"),
            _i("timepoint"),
        ),
        required=True,
    ),
    GtfsTable(
        "calendar.txt",
        "gtfs_calendar",
        (
            _t("service_id"),
            _b("monday"),
            _b("tuesday"),
            _b("wednesday"),
            _b("thursday"),
            _b("friday"),
            _b("saturday"),
            _b("sunday"),
            _d("start_date"),
            _d("end_date"),
        ),
        primary_key=("service_id",),
    ),
    GtfsTable(
        "calendar_dates.txt",
        "gtfs_calendar_dates",
        (_t("service_id"), _d("date"), _i("exception_type")),
        primary_key=("service_id", "date"),
    ),
    GtfsTable(
        "shapes.txt",
        "gtfs_shapes",
        (
            _t("shape_id"),
            _f("shape_pt_lat"),
            _f("shape_pt_lon"),
            _i("shape_pt_sequence"),
            _f("shape_dist_traveled"),
        ),
    ),
    GtfsTable(
        "frequencies.txt",
        "gtfs_frequencies",
        (
            _t("trip_id"),
            _time("start_time"),
            _time("end_time"),
            _i("headway_secs"),
            _i("exact_times"),
        ),
    ),
    GtfsTable(
        "transfers.txt",
        "gtfs_transfers",
        (_t("from_stop_id"), _t("to_stop_id"), _i("transfer_type"), _i("min_transfer_time")),
    ),
)

FEED_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS gtfs_feeds (
  agency_key VARCHAR PRIMARY KEY,
  feed_date DATE NOT NULL,  -- download date, America/Chicago (archive: gtfs/{agency}/{date}.zip)
  source_url VARCHAR,
  sha256 VARCHAR NOT NULL,
  size_bytes BIGINT NOT NULL,
  archive_path VARCHAR,
  loaded_at TIMESTAMPTZ NOT NULL
)
"""


# Built hubs. Each build replaces every row; hub_builds holds the one row describing it.
HUB_DDL = (
    """
CREATE TABLE IF NOT EXISTS hub_builds (
  window_start DATE NOT NULL,  -- service days the build read, both included
  window_end DATE NOT NULL,
  built_at TIMESTAMPTZ NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS hubs (
  hub_id VARCHAR PRIMARY KEY,  -- transfer hub: seed stop key; in-station hub: "station:" + key
  kind VARCHAR NOT NULL,  -- transfer | in_station
  name VARCHAR NOT NULL,
  seed_stop VARCHAR NOT NULL,
  lat DOUBLE NOT NULL,
  lon DOUBLE NOT NULL,
  agencies VARCHAR[] NOT NULL,
  has_rail BOOLEAN NOT NULL,
  members INTEGER NOT NULL,
  route_pairs INTEGER NOT NULL
)
""",
    """
CREATE TABLE IF NOT EXISTS hub_members (
  hub_id VARCHAR NOT NULL,
  stop_key VARCHAR NOT NULL,
  agency_key VARCHAR NOT NULL,
  stop_name VARCHAR NOT NULL,
  lat DOUBLE NOT NULL,
  lon DOUBLE NOT NULL,
  is_rail BOOLEAN NOT NULL,
  distance_m DOUBLE NOT NULL,  -- from the hub's seed stop
  PRIMARY KEY (hub_id, stop_key)
)
""",
    """
CREATE TABLE IF NOT EXISTS hub_member_services (
  hub_id VARCHAR NOT NULL,
  stop_key VARCHAR NOT NULL,
  agency_key VARCHAR NOT NULL,
  route_id VARCHAR NOT NULL,
  direction_id INTEGER  -- NULL when the feed leaves it blank
)
""",
    """
CREATE TABLE IF NOT EXISTS route_pairs (
  hub_id VARCHAR NOT NULL,
  from_stop VARCHAR NOT NULL,
  from_agency VARCHAR NOT NULL,
  from_route VARCHAR NOT NULL,
  from_direction INTEGER,
  to_stop VARCHAR NOT NULL,
  to_agency VARCHAR NOT NULL,
  to_route VARCHAR NOT NULL,
  to_direction INTEGER,
  distance_m DOUBLE NOT NULL,
  walk_s DOUBLE NOT NULL,
  network VARCHAR NOT NULL,  -- in_network | cross_network
  mode_pair VARCHAR NOT NULL,
  from_loop VARCHAR[] NOT NULL,  -- inbound / outbound; empty unless the arriving route is rail
  to_loop VARCHAR[] NOT NULL
)
""",
)
HUB_TABLES = ("hub_builds", "hubs", "hub_members", "hub_member_services", "route_pairs")


def stored_name(col: Column) -> str:
    """Name of the column in DuckDB (time columns become `<prefix>_s`)."""
    if col.kind == "time":
        return col.name.removesuffix("_time") + "_s"
    return col.name


def all_ddl() -> list[str]:
    stmts = [FEED_TABLE_DDL]
    for t in GTFS_TABLES:
        cols = [AGENCY_KEY, *(f"{stored_name(c)} {c.sql_type}" for c in t.columns)]
        if t.primary_key:
            cols.append(f"PRIMARY KEY (agency_key, {', '.join(t.primary_key)})")
        stmts.append(f"CREATE TABLE IF NOT EXISTS {t.table} (\n  " + ",\n  ".join(cols) + "\n)")
    stmts.extend(HUB_DDL)
    return stmts
