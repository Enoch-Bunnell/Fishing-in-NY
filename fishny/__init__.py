"""fishny — rank NY public fishing waters by stocking, weather, and drive time.

The package is small and intentionally split into focused modules:

- :mod:`fishny.config`  — tunable constants (origin coordinates, dataset IDs, weights).
- :mod:`fishny.ingest`  — pull and cache the NY DEC datasets from data.ny.gov.
- :mod:`fishny.weather` — fetch a daily weather forecast (Open-Meteo) per spot.
- :mod:`fishny.travel`  — driving time + distance from the origin (OSRM) with a disk cache.
- :mod:`fishny.score`   — heuristic scoring for ``(water, day)`` pairs.
- :mod:`fishny.cli`     — command-line entry point.

Typical usage from Python::

    from fishny import ingest, weather, travel, score
    waters = ingest.load_waters()

Most users will just run the CLI: ``fishny ingest`` once, then
``fishny recommend`` whenever they want a new ranking.
"""

__version__ = "0.1.0"
