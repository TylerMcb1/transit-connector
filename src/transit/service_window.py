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
from dataclasses import dataclass
from datetime import date, timedelta

from transit.settings import ServiceWindowSettings
from transit.storage.repo import FeedMeta, ServiceWindow, TransitRepo

log = logging.getLogger(__name__)


def first_monday_on_or_after(day: date) -> date:
    return day + timedelta(days=-day.weekday() % 7)


@dataclass(frozen=True)
class _Pattern:
    """When an agency's feed says it runs: days of the week (0 = Monday) with trips anywhere in
    the feed, and dates its calendar_dates.txt changes on purpose (holidays)."""

    weekdays: frozenset[int]
    exceptions: frozenset[date]


def _pattern(repo: TransitRepo, agency_key: str) -> _Pattern:
    cov = repo.service_coverage(agency_key)
    exceptions = frozenset(repo.service_exception_dates(agency_key))
    if cov.start is None or cov.end is None:
        return _Pattern(frozenset(), exceptions)
    days = repo.days_with_service(ServiceWindow(cov.start, cov.end)).get(agency_key, [])
    return _Pattern(frozenset(d.weekday() for d in days), exceptions)


def _uncovered(
    repo: TransitRepo,
    window: ServiceWindow,
    feeds: Collection[FeedMeta],
    patterns: Mapping[str, _Pattern],
) -> str | None:
    """Why some feed lacks service in the window, or None if every feed covers it.

    Checked day by day, not from a feed's first and last service dates: a feed can end its regular
    service and add one later date, leaving weeks with no trips in between. A feed must run trips
    on every day of the window that falls on a day of the week it serves at all (an agency with
    no Sunday service need not run on Sunday), except dates its calendar_dates.txt changes on
    purpose (an agency may close on a holiday).
    """
    served = repo.days_with_service(window)
    every_day = [window.start + timedelta(days=i) for i in range(window.days)]
    for feed in feeds:
        runs = set(served.get(feed.agency_key, ()))
        pattern = patterns[feed.agency_key]
        missing = [
            d
            for d in every_day
            if d.weekday() in pattern.weekdays and d not in pattern.exceptions and d not in runs
        ]
        if missing or not pattern.weekdays:
            shown = ", ".join(map(str, missing[:3])) + (" ..." if len(missing) > 3 else "")
            detail = f"no trips on {shown}" if missing else "no trips at all"
            return (
                f"the {feed.agency_key} feed ({feed.feed_date}) has {detail}, so it does not cover "
                f"the service window {window.start} to {window.end}"
            )
    return None


def resolve_service_window(repo: TransitRepo, settings: ServiceWindowSettings) -> ServiceWindow:
    """The window of service days to model.

    A configured `start` is used as given. Otherwise the window starts on the first Monday on or
    after the newest feed date and, with `skip_holiday_weeks`, moves forward a week at a time
    past weeks in which any feed adds or removes service on some date. Raises if a loaded feed
    runs no trips on a day of the window that it normally serves, since its service would then
    be missing from the model without any error.
    """
    feeds = repo.list_feeds()
    if not feeds:
        raise ValueError("no GTFS feeds are loaded")
    length = timedelta(days=settings.days - 1)
    patterns = {f.agency_key: _pattern(repo, f.agency_key) for f in feeds}

    if settings.start is not None:
        window = ServiceWindow(settings.start, settings.start + length)
        if reason := _uncovered(repo, window, feeds, patterns):
            raise ValueError(f"{reason}; load a newer feed or change service_window.start")
        return window

    holidays = (
        {d for p in patterns.values() for d in p.exceptions}
        if settings.skip_holiday_weeks
        else set()
    )
    start = first_monday_on_or_after(max(f.feed_date for f in feeds))
    skipped: list[str] = []
    while True:
        window = ServiceWindow(start, start + length)
        if reason := _uncovered(repo, window, feeds, patterns):
            if skipped:
                reason += f", after skipping holiday weeks ({'; '.join(skipped)})"
            raise ValueError(f"{reason}; load a newer feed or set service_window.start")
        hit = sorted(d for d in holidays if window.start <= d <= window.end)
        if not hit:
            break
        skipped.append(f"{window.start} to {window.end}: " + ", ".join(map(str, hit)))
        start += timedelta(days=7)
    if skipped:
        log.info(
            "skipped holiday weeks (%s), so the service window is %s to %s",
            "; ".join(skipped),
            window.start,
            window.end,
        )
    return window
