"""Tunable constants for the fishny recommender.

Everything an end user is likely to want to change lives here. The CLI exposes
the most common knobs (drive cap, forecast window, top-N), but if you want to
move the origin to a different town or repurpose the project for another state,
the dataset IDs and origin lat/lon below are the right place to start.

Adapting to another state
-------------------------
- Change ``ORIGIN_NAME`` / ``ORIGIN_LAT`` / ``ORIGIN_LON`` to your home base.
- Replace the ``DATASET_*`` IDs below with equivalents from your state's open
  data portal. The ingest layer expects Socrata-flavoured JSON; if your state
  hosts an ArcGIS feature service instead, you'll need to swap out
  :func:`fishny.ingest._socrata`.
"""

from pathlib import Path

# Repository root and the two runtime-only directories. ``data/`` holds cached
# upstream pulls; ``output/`` holds generated Markdown reports. Both are
# git-ignored — the ``.gitkeep`` files keep the directories tracked.
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"

# Routing origin. Schenectady City Hall vicinity by default — close to the
# centroid of where the project author's friend actually lives. Change these
# three values to retarget the recommender to a different home base.
ORIGIN_NAME = "Schenectady, NY"
ORIGIN_LAT = 42.8142
ORIGIN_LON = -73.9396

# data.ny.gov Socrata dataset IDs (verified public; no auth/API key required).
# The four-by-four ID is the slug at the end of each dataset's URL on
# data.ny.gov, e.g. .../Recommended-Fishing-Lakes-and-Ponds/mw8j-wduf
DATASET_LAKES = "mw8j-wduf"               # Recommended Fishing Lakes and Ponds
DATASET_RIVERS = "jcxg-7gnm"              # Recommended Fishing Rivers and Streams
DATASET_STOCKING_HIST = "e52k-ymww"       # Fish Stocking Lists (Actual): Beginning 2011
DATASET_STOCKING_NONTROUT = "mafq-8m3d"   # Fish Stocking Lists, Actual, Non-Trout
DATASET_STOCKING_CURRENT = "d9y2-n436"    # Current Season Spring Trout Stocking

SOCRATA_BASE = "https://data.ny.gov/resource"

# Open-Meteo: free for non-commercial use, no API key. Returns hourly +
# daily forecasts including ``pressure_msl`` (which the NWS public API does
# not expose at daily granularity, and which is the strongest weather signal
# for fishing — see :mod:`fishny.score`).
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# OSRM public demo router. Fine for a few hundred cached lookups (each spot
# is queried at most once because destinations don't move). For higher
# request volumes, run your own OSRM instance and point this at it.
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"

# Pre-filter waterbodies to a generous haversine (great-circle) box before
# asking OSRM for actual driving times — this avoids paying the ~1 req/sec
# OSRM rate-limit cost for spots that obviously can't be reached in time.
# 2 hr ≈ 100 mi by car in upstate NY; we round up to 130 mi straight-line so
# we don't accidentally exclude a fast spot reached by an indirect route.
MAX_HAVERSINE_MILES = 130

# CLI defaults. All overridable via flags on the ``recommend`` subcommand.
DEFAULT_MAX_DRIVE_MIN = 120
DEFAULT_FORECAST_DAYS = 7
DEFAULT_TOP_N = 10

# Final-score weighting. Each subscore is on a 0..100 scale; the total is a
# weighted average of the three. Adjust these once you've taken the
# recommender out a few times and have a feel for where it's wrong.
#   - WEIGHT_WEATHER dominates: weather changes day-to-day and is the most
#     actionable signal.
#   - WEIGHT_STOCKING is meaningful but slow-moving (a freshly stocked pond
#     stays interesting for weeks).
#   - WEIGHT_TRAVEL is a soft penalty so far-away spots can still surface
#     when the upside is large.
WEIGHT_STOCKING = 35.0
WEIGHT_WEATHER = 45.0
WEIGHT_TRAVEL = 20.0
