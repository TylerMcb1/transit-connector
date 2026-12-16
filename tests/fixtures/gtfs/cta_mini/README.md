# cta_mini

Hand-written GTFS fixture (not recorded from CTA). Exercises: UTF-8 BOM in `agency.txt`,
agency-specific extra columns (`direction`, `schd_trip_id`), a quoted stop name with a comma,
one-digit hours (`7:05:00`), after-midnight times (`25:10:00`), blank non-timepoint times,
an added service date in `calendar_dates.txt`, and no `frequencies.txt` / `transfers.txt`.
