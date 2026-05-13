# fishny

> "Where and when should I go fishing this week?"

`fishny` is a small command-line tool that ranks New York State public
fishing waters by three things an angler actually cares about:

1. **Stocking activity** — how recently (or how soon) NY DEC has put fish in.
2. **Weather** — barometric pressure trend, wind, cloud cover, precipitation, temperature.
3. **Drive time** — how far it actually is from your house, by road, not as the crow flies.

It produces a ranked terminal table and a saved Markdown report you can pull
up on your phone the morning of. It runs entirely on free public APIs (no
keys, no signups) and caches everything sensibly so a repeat run is fast.

The default origin is Schenectady, NY — change [`fishny/config.py`](fishny/config.py)
to point it anywhere. See [Adapting to another region](#adapting-to-another-region).

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

## What it produces

A snapshot of real output (mid-May 2026, Schenectady origin, 2 hr drive cap)
is committed in [examples/sample-output.md](examples/sample-output.md). The
terminal table shows the same picks in a compact form; the Markdown report
adds a per-pick detail section with the full weather breakdown, the species
DEC has reported in that water, and a clickable Google Maps link.

```
                                Top fishing picks
+---------------------------------------------------------------------------+
| Date       | Spot                     | County     | Drive  | Score | Why
| 2026-05-12 | Second Pond (lake)       | Rensselaer | 55 min |    85 | pressure falling sharply; front building through the day; stocking in 34d
| 2026-05-13 | Northville Pond (lake)   | Fulton     | 66 min |    84 | pressure falling sharply; stocking in 3d
| 2026-05-13 | Mohawk River (river)     | Montgomery | 23 min |    78 | pressure falling sharply; 23 min drive (close)
| 2026-05-13 | Kinderhook Creek (river) | Rensselaer | 56 min |    73 | pressure falling sharply
| 2026-05-12 | Kayaderosseras Creek     | Saratoga   | 32 min |    69 | pressure falling sharply
+---------------------------------------------------------------------------+
```

---

## Quickstart

Requires **Python 3.10+** and an internet connection on first run (everything
is cached after that).

```powershell
# Clone
git clone https://github.com/freedomgamingtv/Fishing-in-NY.git
cd Fishing-in-NY

# Create a venv and install (editable install puts `fishny` on your PATH)
python -m venv .venv
.\.venv\Scripts\Activate.ps1     # Windows
# source .venv/bin/activate      # macOS / Linux
pip install -e .

# One-time data ingest (~30 s)
fishny ingest

# Get recommendations
fishny recommend                         # top 10 unique spots, next 7 days, 2 hr cap
fishny recommend --per-day --top-per-day 2  # best 2 spots for each of the next 7 days
fishny recommend --max-drive 60 --top 5  # tight: close picks only
```

Don't want to install? `python -m fishny ingest` works without the install too,
as long as `pip install -r requirements.txt` has been run.

The Markdown report is written to `output/fishing-YYYY-MM-DD.md` on each
recommend run.

---

## How the scoring works

Each `(waterbody, date)` pair gets three subscores in `[0, 100]`, then a
weighted average gives the final score. All thresholds live in
[`fishny/score.py`](fishny/score.py) and the weights in [`fishny/config.py`](fishny/config.py).

### Weather (45% of total)

| Signal | What helps | What hurts |
|---|---|---|
| 24-hour pressure trend | Falling (front incoming) | Rising (high pressure settling in) |
| Intraday pressure delta | Sharp drop morning → evening | — |
| Wind | 3–10 mph chop | >15 mph or dead calm |
| Cloud cover | 30–80% (overcast) | Bluebird sun |
| Precipitation | Light rain (0.05–0.3 in) | Heavy rain, thunderstorm risk |
| Temperature | Mean 55–78 °F | Below 40 or above 88 °F |

Pressure trend dominates because it's the strongest correlator with fish
activity in the angling-folklore literature, and conveniently it's also
the metric that varies most day-to-day so it provides the most signal.

### Stocking (35% of total)

| Recency of nearest event | Score |
|---|---:|
| ≤ 60 days (past or upcoming) | 100 |
| 60–180 days | 75 |
| 180–365 days | 55 |
| > 365 days | 35 |
| No record | 20 (low baseline, not zero) |

Plus a volume bonus (up to +15 for 5,000+ fish in the window) and a
repeat-stocking bonus (up to +6 for 5+ events). Upcoming planned
stockings count too — a pond about to be stocked in 3 days reads as
"stocking in 3d", not "last stocked 363 days ago".

### Travel (20% of total)

Linear ramp: **100** at 0 minutes, **0** at the configured drive cap,
**0** for anything beyond. A 30-min drive scores materially higher than a
90-min one with the same fish and weather.

### Result format

Every pick comes with a one-line "Why" assembled from the strongest
contributing factors, so you can sanity-check the ranker before you fire
up the truck:

> *pressure falling sharply; front building through the day; stocking in 34d; 55 min drive*

---

## Data sources

All free, all public, no API keys.

| Source | Used for | Endpoint |
|---|---|---|
| [Recommended Fishing Lakes and Ponds](https://data.ny.gov/Recreation/Recommended-Fishing-Lakes-and-Ponds/mw8j-wduf) | Waterbody coordinates + reported species (lakes) | data.ny.gov / Socrata |
| [Recommended Fishing Rivers and Streams](https://data.ny.gov/Recreation/Recommended-Fishing-Rivers-And-Streams/jcxg-7gnm) | Waterbody coordinates + reported species (rivers) | data.ny.gov / Socrata |
| [Fish Stocking Lists (Actual): Beginning 2011](https://data.ny.gov/Recreation/Fish-Stocking-Lists-Actual-Beginning-2011/e52k-ymww) | Historical stockings (trout) | data.ny.gov / Socrata |
| [Fish Stocking Lists, Actual, Non-Trout](https://data.ny.gov/Recreation/Fish-Stocking-Lists-Actual-Non-Trout/mafq-8m3d) | Historical stockings (warm-water species) | data.ny.gov / Socrata |
| [Current Season Spring Trout Stocking](https://data.ny.gov/Recreation/Current-Season-Spring-Trout-Stocking/d9y2-n436) | Planned stockings for the current season | data.ny.gov / Socrata |
| [Open-Meteo](https://open-meteo.com/) | Hourly + daily weather forecast (incl. surface pressure) | api.open-meteo.com |
| [OSRM (public demo)](https://project-osrm.org/) | Driving time + distance | router.project-osrm.org |

Caches:

- `data/waters.json`         — deduped waterbody list with coordinates.
- `data/stocking.json`       — recent + upcoming stocking events.
- `data/travel_cache.json`   — driving time per destination (destinations don't move).
- `data/weather_cache/`      — per-location 7-day forecast, 3 hr TTL.
- `data/meta.json`           — provenance/timestamps for the above.

Delete the cache files to force a refresh.

---

## Project layout

```
fishinginNY/
├── fishny/                    # the importable Python package
│   ├── __init__.py            # version + package-level docstring
│   ├── __main__.py            # enables `python -m fishny`
│   ├── config.py              # origin coords, dataset IDs, weights
│   ├── ingest.py              # data.ny.gov pulls + cache
│   ├── weather.py             # Open-Meteo forecast + pressure trend
│   ├── travel.py              # OSRM lookup + on-disk cache
│   ├── score.py               # the scoring heuristic
│   └── cli.py                 # argparse entry point
├── tests/
│   └── test_score.py          # sanity tests for the scoring rules
├── examples/
│   └── sample-output.md       # a real captured report, for reference
├── data/                      # runtime caches (gitignored)
├── output/                    # generated Markdown reports (gitignored)
├── pyproject.toml             # installable package metadata
├── requirements.txt           # convenience for no-install users
├── LICENSE                    # MIT
└── README.md
```

---

## Adapting to another region

`fishny` was built for New York State because that's where the author's
friend fishes, but the scoring layer is region-agnostic. To retarget:

1. **Change the origin.** Edit `ORIGIN_NAME` / `ORIGIN_LAT` / `ORIGIN_LON`
   in [`fishny/config.py`](fishny/config.py).
2. **Swap the data sources.** Replace the five `DATASET_*` IDs with
   equivalents from your state's open data portal. The
   [`fishny.ingest._socrata`](fishny/ingest.py) helper expects a
   Socrata-flavoured JSON endpoint; if your state hosts an ArcGIS feature
   service instead, you'll need a different fetcher.
3. **Adjust normalisation.** Update `_normalize_water` and
   `_normalize_stocking` to match the column names of your new source.

`weather.py`, `travel.py`, and `score.py` should work unchanged anywhere
Open-Meteo and OSRM coverage exists (essentially the whole world).

---

## Development

```powershell
# Install with dev extras
pip install -e ".[dev]"

# Run the scoring tests (no network required)
pytest

# Run the full pipeline end-to-end (hits live APIs)
fishny ingest
fishny recommend --max-drive 60 --top 5
```

The scoring tests are deliberately direction-only — they assert that
falling pressure beats rising pressure, that 15-minute drives beat
2-hour ones, that recent stockings beat 2-year-old ones, etc. They don't
nail down exact numeric scores, so the constants in
[`fishny/score.py`](fishny/score.py) stay easy to tune.

---

## Known gaps / ideas for next

- **Fuzzy waterbody matching.** The stocking lookup is currently exact-name.
  DEC sometimes lists a stocking under a slightly different name than the
  recommended-waters dataset (e.g. an access-point name), in which case the
  recommender reports "no recent stocking" even when there was one.
  A substring + Levenshtein fallback would close most of those gaps.
- **USGS water flow + temperature.** Real-time stream gauges would sharpen
  river picks meaningfully, especially for stocked-trout streams where
  flow/temperature drives feeding behaviour.
- **Tuned weights from real outcomes.** After a few seasons of "did I
  catch fish today?" annotations, the weights in `config.py` can be fitted
  rather than guessed.
- **Lunar phase / solunar table.** A surprisingly large chunk of fishing
  folklore depends on this; would be a one-liner to add.

---

## Contributing

Issues and PRs welcome. The project is small and intentionally low-magic:
each module has a single clear responsibility, and the README's
[How the scoring works](#how-the-scoring-works) section is the canonical
explanation of the heuristic. If you change scoring constants, please run
`pytest` to make sure the direction-tests still pass.

---

## License

[MIT](LICENSE) — do anything you want with it. Attribution appreciated
but not required.

## Acknowledgments

- The NY DEC for publishing the stocking and recommended-waters datasets
  openly on [data.ny.gov](https://data.ny.gov/).
- [Open-Meteo](https://open-meteo.com/) for free, key-less, surprisingly
  detailed weather forecasts.
- [OSRM](https://project-osrm.org/) for an excellent open-source router
  and a generous public demo server.
#   F i s h i n g - i n - N Y  
 