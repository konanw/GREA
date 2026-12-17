from datetime import datetime, timezone

import pytest

from grea.development import qa_progression_clock as clock

NOW = datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc).timestamp()  # 22:00 in UTC+8
HOUR = 3600


def test_time_of_day_is_always_the_next_one_in_its_zone():
    spec = {"timeOfDay": "10:00", "utcOffset": "+08:00"}
    assert clock.shift(spec, 0, NOW, continues=False) == 12 * HOUR
    assert clock.shift({"timeOfDay": "23:15", "utcOffset": "+08:00"}, 0, NOW, continues=False) == 1.25 * HOUR
    # A save already running at 09:00 the next day reaches 10:00 an hour later, not yesterday.
    assert clock.shift(spec, 11 * HOUR, NOW, continues=True) == 12 * HOUR
    assert clock.shift(spec, 13 * HOUR, NOW, continues=True) == 36 * HOUR


def test_weekdays_pick_the_next_open_day():
    # NOW is Tuesday 22:00 in UTC+8.
    spec = {"timeOfDay": "10:00", "utcOffset": "+08:00"}
    assert clock.shift({**spec, "weekdays": ["thu"]}, 0, NOW, continues=False) == 36 * HOUR
    assert clock.shift({**spec, "weekdays": ["tue", "sun"]}, 0, NOW, continues=False) == 4 * 24 * HOUR + 12 * HOUR
    assert clock.shift({**spec, "timeOfDay": "23:00", "weekdays": ["tue"]}, 0, NOW, continues=False) == HOUR


def test_instants_and_relative_shifts():
    assert clock.shift({"at": "2026-12-16T00:00:00+08:00"}, 0, NOW, continues=False) == 2 * HOUR
    assert clock.shift({"offsetSeconds": 86400}, 60, NOW, continues=True) == 86460
    assert clock.shift({"offsetSeconds": -HOUR}, 0, NOW, continues=False) == -HOUR
    assert clock.shift(None, 42, NOW, continues=True) == 42
    with pytest.raises(ValueError, match="backwards"):
        clock.shift({"at": "2026-12-15T22:00:00+08:00"}, HOUR, NOW, continues=True)
    with pytest.raises(ValueError, match="needs a UTC offset"):
        clock.shift({"at": "2026-12-16T00:00:00"}, 0, NOW, continues=False)


def test_environment_value_and_confirmation():
    assert clock.environment_value(95400.25) == "offset:95400.250s"
    assert clock.confirmed({"clockOffsetSeconds": 95400.0}, 95400.25)
    assert not clock.confirmed({}, 95400.25) and not clock.confirmed({"clockOffsetSeconds": True}, 1)
