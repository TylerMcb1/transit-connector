"""Static GTFS feed sources: where each agency publishes its schedule zip."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StaticFeedSource:
    """A static GTFS zip download. Realtime feeds use `LiveFeedSource` (M5)."""

    agency_key: str  # cta | metra | pace; also the archive folder and DB key
    url: str
    requires_key: bool = False
    # If set, `url` is a web page and the zip is the first link on it whose href matches this
    # regex. For agencies that post the feed under a changing (e.g. dated) path.
    link_pattern: str | None = None
    # Short licence summary, copied into the generated data/SOURCES.md.
    license_note: str = ""


FEEDS: dict[str, StaticFeedSource] = {
    "cta": StaticFeedSource(
        agency_key="cta",
        # Public download, no key. Terms: developers_license_agreement.htm inside the zip.
        url="https://www.transitchicago.com/downloads/sch_data/google_transit.zip",
        license_note="CTA developer license (developers_license_agreement.htm inside the zip)",
    ),
    "pace": StaticFeedSource(
        agency_key="pace",
        # Public download, no key. Pace posts one zip at a time under a dated path
        # (/sites/default/files/YYYY-MM/GTFS.zip), so the link is read from its data page.
        # Terms: license_terms.txt inside the zip.
        url="https://www.pacebus.com/route-timetable-data-services",
        link_pattern=r"/GTFS\.zip$",
        license_note=(
            "license_terms.txt inside the zip: redistribution allowed; "
            "the Pace name and logo need permission"
        ),
    ),
    "metra": StaticFeedSource(
        agency_key="metra",
        # The static schedule downloads without a key (the realtime feeds need METRA_API_TOKEN).
        # Use is governed by Metra's developer license (metra.com/developers): data must be
        # redistributed through our own host, never by sending users to Metra's servers.
        url="https://schedules.metrarail.com/gtfs/schedule.zip",
        license_note=(
            "Metra developer license (metra.com/developers): serve the data from our own host"
        ),
    ),
}

# GTFS route_type codes used in the region.
ROUTE_TYPE_NAMES: dict[int, str] = {0: "tram", 1: "subway/metro ('L')", 2: "rail", 3: "bus"}
