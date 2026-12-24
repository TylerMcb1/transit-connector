"""DuckDB implementation of `TransitRepo` (milestones M1–M5)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import fields
from datetime import UTC, date, datetime
from pathlib import Path
from types import TracebackType

import duckdb

from transit.storage.duckdb_schema import (
    GTFS_TABLES,
    HUB_TABLES,
    Column,
    GtfsTable,
    all_ddl,
    stored_name,
)
from transit.storage.repo import (
    FeedMeta,
    HubMemberRow,
    HubMemberServiceRow,
    HubRow,
    HubTables,
    RailStepRow,
    RoutePairRow,
    RouteTypeSummary,
    ServiceCoverage,
    ServiceWindow,
    StopServiceRow,
)

# HH:MM:SS -> seconds after service-day midnight. Hours may exceed 23 (GTFS service day) and may
# have one digit ("7:05:00"). Blank -> NULL.
_TIME_MACRO = """
CREATE OR REPLACE MACRO gtfs_time_s(t) AS (
  CASE WHEN NULLIF(trim(t), '') IS NULL THEN NULL
  ELSE CAST(split_part(trim(t), ':', 1) AS INTEGER) * 3600
     + CAST(split_part(trim(t), ':', 2) AS INTEGER) * 60
     + CAST(split_part(trim(t), ':', 3) AS INTEGER)
  END
)
"""


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def read_csv_header(path: Path) -> list[str]:
    """Column names from a GTFS CSV header (handles a UTF-8 BOM and stray spaces)."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        first = f.readline()
    return [name.strip().strip('"').strip() for name in first.rstrip("\r\n").split(",")]


def _cast(col: Column, present: bool) -> str:
    if not present:
        return f"CAST(NULL AS {col.sql_type})"
    raw = f"NULLIF(trim({_ident(col.name)}), '')"
    match col.kind:
        case "text":
            return raw
        case "int":
            return f"CAST({raw} AS INTEGER)"
        case "float":
            return f"CAST({raw} AS DOUBLE)"
        case "bool":
            return f"(CAST({raw} AS INTEGER) = 1)"
        case "date":
            return f"CAST(strptime({raw}, '%Y%m%d') AS DATE)"
        case "time":
            return f"gtfs_time_s({_ident(col.name)})"
        case _:
            raise ValueError(f"unknown column kind {col.kind!r}")


# SQL fragments shared by the queries below. They work out, for each trip, how many days of the
# service window ($first_day to $last_day, inclusive) it runs on.
#   window_days:  every date in the window.
#   service_days: (agency, service_id, date) for each window date a service runs. A service runs
#                 on a date if calendar.txt marks that weekday inside its start/end range, or
#                 calendar_dates.txt adds that date (exception_type 1), unless calendar_dates.txt
#                 removes it (exception_type 2).
#   trip_days:    each trip and the number of window days its service runs.
_TRIP_DAYS = """
  window_days AS (
    SELECT CAST(d AS DATE) AS date
    FROM unnest(generate_series(
      CAST($first_day AS TIMESTAMP), CAST($last_day AS TIMESTAMP), INTERVAL 1 DAY
    )) AS g(d)
  ),
  service_days AS (
    (SELECT c.agency_key, c.service_id, w.date
       FROM gtfs_calendar c
       JOIN window_days w
         ON w.date BETWEEN c.start_date AND c.end_date
        AND coalesce([c.monday, c.tuesday, c.wednesday, c.thursday, c.friday, c.saturday,
                      c.sunday][isodow(w.date)], false)
     UNION
     SELECT cd.agency_key, cd.service_id, cd.date
       FROM gtfs_calendar_dates cd JOIN window_days w ON w.date = cd.date
      WHERE cd.exception_type = 1)
    EXCEPT
    SELECT cd.agency_key, cd.service_id, cd.date
      FROM gtfs_calendar_dates cd JOIN window_days w ON w.date = cd.date
     WHERE cd.exception_type = 2
  ),
  trip_days AS (
    SELECT t.agency_key, t.trip_id, count(*) AS days
      FROM gtfs_trips t JOIN service_days s USING (agency_key, service_id)
     GROUP BY ALL
  )
"""


class DuckDBRepo:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(path))
        for stmt in all_ddl():
            self.con.execute(stmt)
        self.con.execute(_TIME_MACRO)

    # -- context manager -------------------------------------------------------------------
    def __enter__(self) -> DuckDBRepo:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self.con.close()

    # -- writes ----------------------------------------------------------------------------
    def load_gtfs_feed(self, meta: FeedMeta, files: Mapping[str, Path]) -> None:
        self.con.execute("BEGIN TRANSACTION")
        try:
            for table in GTFS_TABLES:
                self.con.execute(
                    f"DELETE FROM {table.table} WHERE agency_key = ?", [meta.agency_key]
                )
                if table.file in files:
                    self._insert_table(meta.agency_key, table, files[table.file])
            self.con.execute(
                "INSERT OR REPLACE INTO gtfs_feeds VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    meta.agency_key,
                    meta.feed_date,
                    meta.source_url,
                    meta.sha256,
                    meta.size_bytes,
                    meta.archive_path,
                    datetime.now(UTC),
                ],
            )
            self.con.execute("COMMIT")
        except Exception:
            self.con.execute("ROLLBACK")
            raise

    def replace_hubs(self, tables: HubTables) -> None:
        self.con.execute("BEGIN TRANSACTION")
        try:
            for table in HUB_TABLES:
                self.con.execute(f"DELETE FROM {table}")
            self.con.execute(
                "INSERT INTO hub_builds VALUES ($start, $end, $built_at)",
                {
                    "start": tables.window.start,
                    "end": tables.window.end,
                    "built_at": datetime.now(UTC),
                },
            )
            self._insert_rows("hubs", HubRow, tables.hubs)
            self._insert_rows("hub_members", HubMemberRow, tables.members)
            self._insert_rows("hub_member_services", HubMemberServiceRow, tables.services)
            self._insert_rows("route_pairs", RoutePairRow, tables.pairs)
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise

    def _insert_rows(self, table: str, row_type: type, rows: Sequence[object]) -> None:
        """Insert dataclass rows in one statement: each field is passed as a list and unnested.

        Field names match the table's column names. Much faster than one INSERT per row.
        """
        if not rows:
            return
        names = [f.name for f in fields(row_type)]
        columns = {
            name: [list(v) if isinstance(v, tuple) else v for v in (getattr(r, name) for r in rows)]
            for name in names
        }
        select = ", ".join(f"unnest(${n}) AS {_ident(n)}" for n in names)
        self.con.execute(f"INSERT INTO {table} BY NAME SELECT {select}", columns)

    def hub_table_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for table in HUB_TABLES:
            row = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()
            counts[table] = int(row[0]) if row else 0
        return counts

    def _insert_table(self, agency_key: str, table: GtfsTable, csv_path: Path) -> None:
        header = read_csv_header(csv_path)
        if not any(header):
            return  # empty file
        columns = "{" + ", ".join(f"{_sql_str(h)}: 'VARCHAR'" for h in header) + "}"
        present = set(header)
        target = ", ".join(["agency_key", *(stored_name(c) for c in table.columns)])
        select = ", ".join(_cast(c, c.name in present) for c in table.columns)
        sql = (
            f"INSERT INTO {table.table} ({target}) "
            f"SELECT {_sql_str(agency_key)}, {select} "
            f"FROM read_csv({_sql_str(str(csv_path))}, header = true, auto_detect = false, "
            f"delim = ',', quote = '\"', escape = '\"', columns = {columns})"
        )
        try:
            self.con.execute(sql)
        except duckdb.Error as e:
            raise ValueError(f"{agency_key}: failed to load {table.file}: {e}") from e

    # -- reads -----------------------------------------------------------------------------
    def list_feeds(self) -> list[FeedMeta]:
        rows = self.con.execute(
            """
            SELECT agency_key, feed_date, sha256, size_bytes, source_url, archive_path
            FROM gtfs_feeds ORDER BY agency_key
            """
        ).fetchall()
        return [FeedMeta(r[0], r[1], r[2], int(r[3]), r[4], r[5]) for r in rows]

    def stop_service(self, window: ServiceWindow) -> list[StopServiceRow]:
        rows = self.con.execute(
            "WITH"
            + _TRIP_DAYS
            + """,
            events AS (
              SELECT st.agency_key, st.stop_id, t.route_id, t.direction_id, td.days,
                     st.stop_sequence = min(st.stop_sequence) OVER trip AS is_first,
                     st.stop_sequence = max(st.stop_sequence) OVER trip AS is_last,
                     coalesce(st.pickup_type, 0) AS pickup_type,
                     coalesce(st.drop_off_type, 0) AS drop_off_type
              FROM gtfs_stop_times st
              JOIN gtfs_trips t USING (agency_key, trip_id)
              JOIN trip_days td USING (agency_key, trip_id)
              WINDOW trip AS (PARTITION BY st.agency_key, st.trip_id)
            ),
            served AS (
              SELECT agency_key, stop_id, route_id, direction_id,
                     sum(days) AS departures,
                     coalesce(sum(days) FILTER (WHERE NOT is_first AND drop_off_type <> 1), 0)
                       AS alight_events,
                     coalesce(sum(days) FILTER (WHERE NOT is_last AND pickup_type <> 1), 0)
                       AS board_events
              FROM events
              GROUP BY ALL
            )
            SELECT v.agency_key, v.stop_id, s.stop_name, s.stop_lat, s.stop_lon,
                   s.parent_station, p.stop_name, p.stop_lat, p.stop_lon,
                   v.route_id, v.direction_id, r.route_type, v.departures,
                   v.alight_events, v.board_events
            FROM served v
            JOIN gtfs_stops s ON s.agency_key = v.agency_key AND s.stop_id = v.stop_id
            LEFT JOIN gtfs_stops p
              ON p.agency_key = s.agency_key AND p.stop_id = s.parent_station
            JOIN gtfs_routes r ON r.agency_key = v.agency_key AND r.route_id = v.route_id
            WHERE s.stop_lat IS NOT NULL AND s.stop_lon IS NOT NULL
            ORDER BY v.agency_key, v.stop_id, v.route_id, v.direction_id
            """,
            {"first_day": window.start, "last_day": window.end},
        ).fetchall()
        return [StopServiceRow(*row) for row in rows]

    def rail_steps(self, route_types: Collection[int], window: ServiceWindow) -> list[RailStepRow]:
        if not route_types:
            return []
        rows = self.con.execute(
            "WITH"
            + _TRIP_DAYS
            + """,
            seq AS (
              SELECT st.agency_key, t.route_id, t.direction_id,
                     coalesce(s.parent_station, s.stop_id) AS stop_key,
                     s.stop_lat AS lat, s.stop_lon AS lon,
                     lag(s.stop_lat) OVER w AS prev_lat, lag(s.stop_lon) OVER w AS prev_lon,
                     lead(s.stop_lat) OVER w AS next_lat, lead(s.stop_lon) OVER w AS next_lon
              FROM gtfs_stop_times st
              JOIN gtfs_trips t USING (agency_key, trip_id)
              JOIN trip_days USING (agency_key, trip_id)
              JOIN gtfs_routes r USING (agency_key, route_id)
              JOIN gtfs_stops s ON s.agency_key = st.agency_key AND s.stop_id = st.stop_id
              WHERE list_contains($route_types, r.route_type)
              WINDOW w AS (PARTITION BY st.agency_key, st.trip_id ORDER BY st.stop_sequence)
            )
            SELECT agency_key, route_id, direction_id, stop_key, lat, lon,
                   prev_lat, prev_lon, next_lat, next_lon, count(*) AS trips
            FROM seq
            GROUP BY ALL
            ORDER BY ALL
            """,
            {
                "first_day": window.start,
                "last_day": window.end,
                "route_types": sorted(route_types),
            },
        ).fetchall()
        return [RailStepRow(*row) for row in rows]

    def gtfs_row_counts(self, agency_key: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for table in GTFS_TABLES:
            row = self.con.execute(
                f"SELECT count(*) FROM {table.table} WHERE agency_key = ?", [agency_key]
            ).fetchone()
            counts[table.table] = int(row[0]) if row else 0
        return counts

    def service_coverage(self, agency_key: str) -> ServiceCoverage:
        row = self.con.execute(
            """
            SELECT min(d_start), max(d_end) FROM (
              SELECT start_date AS d_start, end_date AS d_end
                FROM gtfs_calendar WHERE agency_key = $agency_key
              UNION ALL
              SELECT date, date FROM gtfs_calendar_dates
                WHERE agency_key = $agency_key AND exception_type = 1
            )
            """,
            {"agency_key": agency_key},
        ).fetchone()
        return ServiceCoverage(start=row[0], end=row[1]) if row else ServiceCoverage(None, None)

    def days_with_service(self, window: ServiceWindow) -> dict[str, list[date]]:
        rows = self.con.execute(
            "WITH"
            + _TRIP_DAYS
            + """
            SELECT DISTINCT s.agency_key, s.date
            FROM service_days s
            JOIN gtfs_trips t USING (agency_key, service_id)
            ORDER BY s.agency_key, s.date
            """,
            {"first_day": window.start, "last_day": window.end},
        ).fetchall()
        days: dict[str, list[date]] = {}
        for agency_key, day in rows:
            days.setdefault(agency_key, []).append(day)
        return days

    def service_exception_dates(self, agency_key: str) -> list[date]:
        rows = self.con.execute(
            "SELECT DISTINCT date FROM gtfs_calendar_dates WHERE agency_key = ? ORDER BY date",
            [agency_key],
        ).fetchall()
        return [r[0] for r in rows]

    def route_type_summary(self, agency_key: str) -> list[RouteTypeSummary]:
        rows = self.con.execute(
            """
            SELECT r.route_type, count(DISTINCT r.route_id), count(t.trip_id)
            FROM gtfs_routes r
            LEFT JOIN gtfs_trips t USING (agency_key, route_id)
            WHERE r.agency_key = ?
            GROUP BY r.route_type ORDER BY r.route_type
            """,
            [agency_key],
        ).fetchall()
        return [
            RouteTypeSummary(int(rt), int(n_routes), int(n_trips)) for rt, n_routes, n_trips in rows
        ]
