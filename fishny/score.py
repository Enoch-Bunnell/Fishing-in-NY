"""Heuristic scoring for ``(water, day)`` pairs.

The scoring model is deliberately a transparent rule set, not an ML model:

- We don't have labelled "good fishing day" data to train against.
- A rule set is easy to understand, easy to explain in the report's
  human-readable "reason" string, and easy for the user to tune by
  bumping numbers in :mod:`fishny.config` or directly in this module.

Each subscore lives in ``[0, 100]``. The total returned by
:func:`score_total` is a weighted average using the weights from
:mod:`fishny.config`. Alongside the number every scorer returns a
:class:`Subscore` whose ``notes`` collect human-readable factors; the
top-N report builds its "Why" column from those.

The numeric thresholds below come from common angler heuristics:
falling barometric pressure (front incoming) is the strongest weather
signal; light wind and partial cloud cover beat both dead-calm/sunny and
howling-with-rain extremes; recently or imminently stocked waters
out-fish the same water two seasons later. Tune the constants once you've
taken the recommender out a few times and have a sense of where it's wrong.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import config


@dataclass
class Subscore:
    """A single scoring axis.

    ``value`` is on a 0..100 scale (clamped). ``notes`` collects the
    human-readable factors that drove the value, in the order they were
    applied — :func:`build_reason` picks a few of these to assemble the
    one-line "why" shown in the report.
    """

    value: float
    notes: list[str]


def score_stocking(stocking_entry: Optional[dict]) -> Subscore:
    """Score how recently/heavily the waterbody has been (or is about to be) stocked.

    ``stocking_entry`` is the per-waterbody dict produced by
    :func:`fishny.ingest.summarize_stocking`, or ``None`` for waters with
    no stocking history within the index window. Returns a low baseline
    rather than zero for "no record" since unrecorded ≠ unfished — there's
    just no positive signal.
    """
    if not stocking_entry or not stocking_entry["events_recent"]:
        return Subscore(20.0, ["no recent stocking on record"])

    notes: list[str] = []
    recency = stocking_entry["most_recent_days"]
    is_future = stocking_entry.get("most_recent_is_future", False)
    total = stocking_entry["total_recent"]
    events = stocking_entry["events_recent"]

    def _stock_note(days: int) -> str:
        return f"stocking in {days}d" if is_future else f"stocked {days}d ago"

    # Recency is the dominant factor: a recently/imminently stocked water
    # holds more catchable fish than the same water a year later.
    if recency is None:
        recency_score = 20.0
    elif recency <= 60:
        recency_score = 100.0
        notes.append(_stock_note(recency))
    elif recency <= 180:
        recency_score = 75.0
        notes.append(_stock_note(recency))
    elif recency <= 365:
        recency_score = 55.0
        notes.append(_stock_note(recency))
    else:
        recency_score = 35.0
        notes.append(f"last stocked {recency}d ago")

    # Volume bonus: a 5,000-fish stocking is qualitatively different from
    # 50 fish — both for fish-per-acre density and for how long that
    # density persists before being fished out.
    if total >= 5000:
        volume_bonus = 15
    elif total >= 1000:
        volume_bonus = 8
    elif total >= 200:
        volume_bonus = 3
    else:
        volume_bonus = 0

    # Repeat bonus: waters DEC stocks year after year are typically
    # well-managed fisheries with reliable habitat.
    if events >= 5:
        repeat_bonus = 6
    elif events >= 2:
        repeat_bonus = 3
    else:
        repeat_bonus = 0

    value = min(100.0, recency_score + volume_bonus + repeat_bonus)
    if total >= 500:
        notes.append(f"{total:,} fish across {events} events")
    return Subscore(value, notes)


def score_weather(day: dict) -> Subscore:
    """Score the weather for one day at one location.

    ``day`` is one of the dicts returned by :func:`fishny.weather.fetch_daily`,
    after being annotated with ``pressure_trend_24h`` by
    :func:`fishny.weather.add_pressure_trend`.

    Starts from a 50/100 neutral baseline and adds/subtracts based on
    pressure, wind, cloud cover, precipitation, and temperature, then
    clamps to ``[0, 100]``.
    """
    value = 50.0
    notes: list[str] = []

    # Day-over-day pressure trend is the single strongest signal.
    # Falling = front incoming = fish feed actively. Rising = high
    # pressure settling in = sluggish.
    delta24 = day.get("pressure_trend_24h", 0.0)
    if delta24 <= -4:
        value += 22; notes.append("pressure falling sharply")
    elif delta24 <= -2:
        value += 14; notes.append("pressure falling")
    elif delta24 <= 1:
        value += 4
    elif delta24 <= 3:
        value -= 6; notes.append("pressure rising")
    else:
        value -= 16; notes.append("pressure rising sharply")

    # Intraday pressure delta (morning -> afternoon) catches "the front
    # arrives this afternoon" days that the 24h trend would dilute.
    intraday = day.get("pressure_delta_hpa", 0.0)
    if intraday <= -2:
        value += 4; notes.append("front building through the day")

    # Wind: a light chop breaks up surface light and gets fish less
    # spooky; dead calm is too clear and high wind makes casting/boating
    # miserable and pushes baitfish off-structure.
    wind = day["wind_mean_mph"]
    if 3 <= wind <= 10:
        value += 8; notes.append(f"light wind {wind:.0f} mph")
    elif 10 < wind <= 15:
        pass  # acceptable but not a positive
    elif wind > 15:
        value -= 10; notes.append(f"high wind {wind:.0f} mph")
    elif wind < 2:
        value -= 3; notes.append("dead calm")

    # Cloud cover: overcast hides anglers and makes fish bold; bluebird
    # sun is the opposite. Thick overcast (>90%) is fine but doesn't
    # earn a positive call-out beyond "overcast".
    cloud = day["cloud_cover_mean"]
    if 30 <= cloud <= 80:
        value += 6; notes.append(f"{cloud:.0f}% clouds")
    elif cloud > 90:
        notes.append("overcast")

    # Precipitation: a light, steady rain is famously good — bugs get
    # knocked into the water, low light makes fish brave. Heavy rain or
    # thunderstorms are bad both for the fish and for the angler.
    precip = day["precip_total_in"]
    if precip <= 0.05:
        if day["precip_prob_max"] <= 30:
            value += 2
    elif precip <= 0.3:
        value += 5; notes.append(f"light rain {precip:.2f}\"")
    elif precip <= 0.7:
        value -= 6; notes.append(f"moderate rain {precip:.2f}\"")
    else:
        value -= 16; notes.append(f"heavy rain {precip:.2f}\"")
    if day["precip_prob_max"] >= 80 and precip < 0.1:
        value -= 3; notes.append("storm risk")

    # Temperature: most NY species are most active in the 55–78°F range.
    # Extreme cold or heat reduces metabolism and feeding.
    tmean = day["temp_mean_f"]
    if 55 <= tmean <= 78:
        value += 5; notes.append(f"mild {tmean:.0f}°F")
    elif tmean < 40 or tmean > 88:
        value -= 8; notes.append(f"harsh {tmean:.0f}°F")

    return Subscore(max(0.0, min(100.0, value)), notes)


def score_travel(drive_minutes: float, max_drive_minutes: float) -> Subscore:
    """Linear penalty: 100 at 0 minutes, 0 at the user's drive cap, 0 beyond.

    A simple linear ramp does the right thing: a 30-min drive scores
    materially higher than a 90-min one (with the same fish + weather),
    and anything past the cap is excluded from the ranking entirely.
    """
    if drive_minutes <= 0:
        return Subscore(100.0, [])
    if drive_minutes >= max_drive_minutes:
        return Subscore(0.0, [f"{drive_minutes:.0f} min drive (at cap)"])
    value = 100.0 * (1.0 - drive_minutes / max_drive_minutes)
    if drive_minutes <= 30:
        note = f"{drive_minutes:.0f} min drive (close)"
    elif drive_minutes <= 60:
        note = f"{drive_minutes:.0f} min drive"
    else:
        note = f"{drive_minutes:.0f} min drive (far)"
    return Subscore(value, [note])


def score_total(stocking_sub: Subscore, weather_sub: Subscore, travel_sub: Subscore) -> float:
    """Combine the three subscores into the final 0..100 score using config weights."""
    return (
        config.WEIGHT_STOCKING * stocking_sub.value / 100.0
        + config.WEIGHT_WEATHER * weather_sub.value / 100.0
        + config.WEIGHT_TRAVEL * travel_sub.value / 100.0
    )


def build_reason(weather_sub: Subscore, stocking_sub: Subscore, travel_sub: Subscore) -> str:
    """Stitch a short "Why" string from the most informative notes across subscores.

    The order (weather first, then stocking, then travel) reflects what an
    angler typically wants to know about a recommendation: "what does the
    weather look like?" then "is there fish there?" then "how far is it?"
    """
    parts: list[str] = []
    parts.extend(weather_sub.notes[:2])
    parts.extend(stocking_sub.notes[:1])
    parts.extend(travel_sub.notes[:1])
    return "; ".join(parts) if parts else "general fit"
