"""Which service days the model reads from the GTFS feeds.

A downloaded feed can hold more than one schedule: CTA, for example, publishes the next schedule
weeks before it starts, so one file covers both the old and the new timetable. Counting every
trip in the file would mix the two. The model instead reads one window of service days, the same
for every agency, and counts only trips that run on those days.

By default the window also avoids holiday weeks. Agencies mark holiday service in
calendar_dates.txt, by removing regular service on a date and adding special service; a week with
any such date in any feed is not a typical week, so the window moves on to the next one.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from datetime import date, timedelta

from transit.settings import ServiceWindowSettings
from transit.storage.repo import FeedMeta, ServiceCoverage, ServiceWindow, TransitRepo

log = logging.getLogger(__name__)


def first_monday_on_or_after(day: date) -> date:
    return day + timedelta(days=-day.weekday() % 7)


def _uncovered(
    window: ServiceWindow, feeds: Collection[FeedMeta], coverage: Mapping[str, ServiceCoverage]
) -> str | None:
    """Why the window falls outside some feed's service, or None if every feed covers it."""
    for feed in feeds:
        cov = coverage[feed.agency_key]
        if cov.start is None or cov.end is None or cov.start > window.start or cov.end < window.end:
            return (
                f"the {feed.agency_key} feed ({feed.feed_date}) has service from {cov.start} to "
                f"{cov.end}, which does not cover the service window {window.start} to "
                f"{window.end}"
            )
    return None


def resolve_service_window(repo: TransitRepo, settings: ServiceWindowSettings) -> ServiceWindow:
    """The window of service days to model.

    A configured `start` is used as given. Otherwise the window starts on the first Monday on or
    after the newest feed date and, with `skip_holiday_weeks`, moves forward a week at a time
    past weeks in which any feed adds or removes service on some date. Raises if a loaded feed
    has no service on some day of the window, since its trips would then be missing from the
    model without any error.
    """
    feeds = repo.list_feeds()
    if not feeds:
        raise ValueError("no GTFS feeds are loaded")
    coverage = {f.agency_key: repo.service_coverage(f.agency_key) for f in feeds}
    length = timedelta(days=settings.days - 1)

    if settings.start is not None:
        window = ServiceWindow(settings.start, settings.start + length)
        if reason := _uncovered(window, feeds, coverage):
            raise ValueError(f"{reason}; load a newer feed or change service_window.start")
        return window

    holidays = (
        {d for f in feeds for d in repo.service_exception_dates(f.agency_key)}
        if settings.skip_holiday_weeks
        else set()
    )
    start = first_monday_on_or_after(max(f.feed_date for f in feeds))
    skipped: list[str] = []
    while True:
        window = ServiceWindow(start, start + length)
        if reason := _uncovered(window, feeds, coverage):
            if skipped:
                reason += f", after skipping holiday weeks ({'; '.join(skipped)})"
            raise ValueError(f"{reason}; load a newer feed or set service_window.start")
        hit = sorted(d for d in holidays if window.start <= d <= window.end)
        if not hit:
            break
        skipped.append(f"{window.start} to {window.end}: " + ", ".join(map(str, hit)))
        start += timedelta(days=7)
    if skipped:
        log.info("service window %s to %s; skipped %s", window.start, window.end, skipped)
    return window
