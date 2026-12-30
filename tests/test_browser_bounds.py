from datetime import datetime, timezone
from orchard_dashboard.adapters.browser_session import station_bound


def test_station_clock_bounds():
    for month, hour in [(12, 10), (7, 11)]:
        instant = datetime(2026, month, 20, 8, tzinfo=timezone.utc)
        bound = station_bound(instant, 'Europe/Bucharest')
        assert datetime.fromtimestamp(bound, timezone.utc) == instant.replace(hour=hour)
