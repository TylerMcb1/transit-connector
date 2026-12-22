"""Which service days the model reads from the GTFS feeds.

A downloaded feed can hold more than one schedule: CTA, for example, publishes the next schedule
weeks before it starts, so one file covers both the old and the new timetable. Counting every
trip in the file would mix the two. The model instead reads one window of service days, the same
for every agency, and counts only trips that run on those days.
"""

from __future__ import annotations

from datetime import date, timedelta

from transit.settings import ServiceWindowSettings
from transit.storage.repo import ServiceWindow, TransitRepo


def first_monday_on_or_after(day: date) -> date:
    return day + timedelta(days=-day.weekday() % 7)


def resolve_service_window(repo: TransitRepo, settings: ServiceWindowSettings) -> ServiceWindow:
    """The configured window, or by default `days` days from the first Monday on or after the
    newest feed date. Raises if a loaded feed has no service on some day of the window, since its
    trips would then be missing from the model without any error."""
    feeds = repo.list_feeds()
    if not feeds:
        raise ValueError("no GTFS feeds are loaded")
    start = settings.start or first_monday_on_or_after(max(f.feed_date for f in feeds))
    window = ServiceWindow(start, start + timedelta(days=settings.days - 1))
    for feed in feeds:
        cov = repo.service_coverage(feed.agency_key)
        if cov.start is None or cov.end is None or cov.start > window.start or cov.end < window.end:
            raise ValueError(
                f"the {feed.agency_key} feed ({feed.feed_date}) has service from {cov.start} to "
                f"{cov.end}, which does not cover the service window {window.start} to "
                f"{window.end}; load a newer feed or set service_window.start"
            )
    return window
