# hub_spot_check

Recorded 2026-12-22 from the CTA, Metra and Pace static GTFS feeds downloaded 2026-12-17
(versions and checksums in `recording.yaml`), for the service window 2027-01-04 to 2027-01-10.

These are not GTFS files. They are the two kinds of row the hub build reads from the repo,
already summed over the service window:

- `stop_service.csv`: one row per stop, route and direction with service in the window
  (`StopServiceRow`), for every stop within 1,600 m of a station named in
  `config/hub_spot_checks.yaml`.
- `rail_steps.csv`: where trains go next from those rail stations (`RailStepRow`), for the
  Loop direction of each rail line.

`tests/test_hub_spot_check.py` builds the hubs from these rows and runs the spot checks, so CI
checks the same places as a local run without downloading feeds. The radius reaches well past
one hub because which stops seed hubs near a place depends on their own neighbors: at 800 m,
the Clark/Lake hub already comes out different from a build on the full feeds, while at 1,200 m
and 1,600 m every spot-check hub matches it exactly.

Re-record after loading newer feeds, or after changing the spot-check list:

```sh
uv run python -m transit.hubs record-fixture
```
