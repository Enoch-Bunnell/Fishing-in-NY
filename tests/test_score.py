"""Sanity tests for the scoring heuristic.

These tests don't hit the network or the cache — they just feed
hand-constructed dicts through :mod:`fishny.score` and assert the
direction of the resulting score. The point isn't to nail down exact
numbers (those should be tunable) but to make sure the rule set keeps
behaving sensibly as the constants are edited.

Run with::

    pip install -e ".[dev]"
    pytest
"""

from __future__ import annotations

from fishny import score


# --------------------------------------------------------------------------- #
# Weather                                                                     #
# --------------------------------------------------------------------------- #


def _weather_day(**overrides) -> dict:
    """Build a 'neutral' weather day dict and apply overrides."""
    day = {
        "date": "2026-05-15",
        "temp_max_f": 68.0,
        "temp_min_f": 50.0,
        "temp_mean_f": 60.0,
        "pressure_mean_hpa": 1015.0,
        "pressure_delta_hpa": 0.0,
        "pressure_trend_24h": 0.0,
        "wind_max_mph": 8.0,
        "wind_mean_mph": 5.0,
        "precip_total_in": 0.0,
        "precip_prob_max": 10.0,
        "cloud_cover_mean": 50.0,
    }
    day.update(overrides)
    return day


def test_weather_falling_pressure_beats_rising():
    falling = score.score_weather(_weather_day(pressure_trend_24h=-5.0))
    rising = score.score_weather(_weather_day(pressure_trend_24h=+5.0))
    assert falling.value > rising.value
    assert any("falling" in n for n in falling.notes)
    assert any("rising" in n for n in rising.notes)


def test_weather_high_wind_penalised():
    breezy = score.score_weather(_weather_day(wind_mean_mph=6))
    gale = score.score_weather(_weather_day(wind_mean_mph=22))
    assert breezy.value > gale.value


def test_weather_heavy_rain_penalised():
    drizzle = score.score_weather(_weather_day(precip_total_in=0.1))
    deluge = score.score_weather(_weather_day(precip_total_in=1.2))
    assert drizzle.value > deluge.value


def test_weather_extreme_temperature_penalised():
    mild = score.score_weather(_weather_day(temp_mean_f=65))
    arctic = score.score_weather(_weather_day(temp_mean_f=28))
    assert mild.value > arctic.value


def test_weather_score_stays_in_bounds():
    """Even the pile-on-everything cases shouldn't go outside [0, 100]."""
    awful = score.score_weather(
        _weather_day(
            pressure_trend_24h=+10.0,
            wind_mean_mph=30,
            precip_total_in=2.0,
            temp_mean_f=15,
        )
    )
    great = score.score_weather(
        _weather_day(
            pressure_trend_24h=-6.0,
            pressure_delta_hpa=-3.0,
            wind_mean_mph=6,
            cloud_cover_mean=60,
            precip_total_in=0.15,
            temp_mean_f=68,
        )
    )
    assert 0.0 <= awful.value <= 100.0
    assert 0.0 <= great.value <= 100.0
    assert great.value > awful.value


# --------------------------------------------------------------------------- #
# Stocking                                                                    #
# --------------------------------------------------------------------------- #


def test_stocking_recent_beats_old():
    recent = score.score_stocking({
        "total_recent": 600, "events_recent": 2,
        "most_recent_days": 30, "most_recent_is_future": False, "species": ["Brown Trout"],
    })
    old = score.score_stocking({
        "total_recent": 600, "events_recent": 2,
        "most_recent_days": 400, "most_recent_is_future": False, "species": ["Brown Trout"],
    })
    assert recent.value > old.value


def test_stocking_no_record_returns_low_baseline():
    """A water with no DEC stocking record shouldn't score zero — unrecorded ≠ unfishable."""
    sub = score.score_stocking(None)
    assert 0 < sub.value < 40


def test_stocking_future_event_phrased_as_upcoming():
    sub = score.score_stocking({
        "total_recent": 300, "events_recent": 1,
        "most_recent_days": 5, "most_recent_is_future": True, "species": ["Rainbow Trout"],
    })
    assert any("stocking in" in n for n in sub.notes)


# --------------------------------------------------------------------------- #
# Travel                                                                      #
# --------------------------------------------------------------------------- #


def test_travel_short_beats_long():
    close = score.score_travel(15, max_drive_minutes=120)
    far = score.score_travel(110, max_drive_minutes=120)
    assert close.value > far.value


def test_travel_over_cap_is_zero():
    over = score.score_travel(150, max_drive_minutes=120)
    assert over.value == 0.0


# --------------------------------------------------------------------------- #
# Combined                                                                    #
# --------------------------------------------------------------------------- #


def test_score_total_is_weighted_average():
    """Total should fall between the min and max of the three subscores."""
    a = score.Subscore(100.0, [])
    b = score.Subscore(50.0, [])
    c = score.Subscore(0.0, [])
    total = score.score_total(a, b, c)
    assert 0.0 < total < 100.0
