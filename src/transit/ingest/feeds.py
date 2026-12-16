"""Static GTFS feed sources (HANDOFF §5.1). Metra and Pace are added later in M1."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FeedSource:
    agency_key: str  # cta | metra | pace; also the archive folder and DB key
    name: str
    url: str
    requires_key: bool = False


FEEDS: dict[str, FeedSource] = {
    "cta": FeedSource(
        agency_key="cta",
        name="Chicago Transit Authority",
        # Public download, no key. Terms: developers_license_agreement.htm inside the zip.
        url="https://www.transitchicago.com/downloads/sch_data/google_transit.zip",
    ),
}

# GTFS route_type codes used in the region.
ROUTE_TYPE_NAMES: dict[int, str] = {0: "tram", 1: "subway/metro ('L')", 2: "rail", 3: "bus"}
