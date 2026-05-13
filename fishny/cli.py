"""Command-line entry point for fishny.

The CLI is intentionally simple: two subcommands, both of which leave their
durable state in the gitignored ``data/`` and ``output/`` directories.

::

    fishny ingest                # one time (or whenever you want fresh data)
    fishny recommend             # default: top 10 unique spots, 7d, 2hr cap
    fishny recommend --per-day   # alt mode: top picks per day

If installed via ``pip install -e .`` (or any install), the ``fishny``
script is on your PATH. Without install, ``python -m fishny`` works the
same way.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from typing import Iterable

from rich.console import Console
from rich.table import Table

from . import __version__, config, ingest, score, travel, weather

console = Console()


def _waterbody_key(name: str) -> str:
    """Normalize a waterbody name for cross-dataset matching (lowercased, stripped)."""
    return name.strip().lower()


# --------------------------------------------------------------------------- #
# Subcommand handlers                                                         #
# --------------------------------------------------------------------------- #


def cmd_ingest(_args: argparse.Namespace) -> int:
    """Pull + cache the DEC datasets. Idempotent; safe to re-run any time."""
    result = ingest.ingest_all(verbose=True)
    console.print(
        f"[green]OK[/green] Cached {result['waters']} reachable waters "
        f"and {result['stocking']} stocking events."
    )
    return 0


def cmd_recommend(args: argparse.Namespace) -> int:
    """End-to-end recommend flow: route + weather + score + render."""
    try:
        waters = ingest.load_waters()
        stocking = ingest.load_stocking()
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        return 2

    stocking_idx = ingest.summarize_stocking(stocking)

    console.print(
        f"[bold]Origin:[/bold] {config.ORIGIN_NAME}  "
        f"[bold]Window:[/bold] next {args.days}d  "
        f"[bold]Max drive:[/bold] {args.max_drive} min"
    )
    console.print(
        f"Routing {len(waters)} candidate waters via OSRM (cached after first run)..."
    )
    reachable = travel.populate(waters, max_minutes=args.max_drive, verbose=True)
    console.print(f"  -> {len(reachable)} within {args.max_drive}-min drive.")

    if not reachable:
        console.print("[yellow]No waters within drive cap. Try --max-drive 180.[/yellow]")
        return 1

    console.print(f"Fetching weather for {len(reachable)} spots...")
    picks = _score_all(reachable, stocking_idx, args)

    # Three different ways to slice the scored picks. The default
    # (unique-by-spot) is what most users want; per-day and dup-allowed are
    # there for power users.
    if args.per_day:
        top = _top_per_day(picks, args.top_per_day)
    elif args.allow_dup_spots:
        top = sorted(picks, key=lambda p: p["score"], reverse=True)[: args.top]
    else:
        top = _top_unique_spots(picks, args.top)

    _print_table(top)
    md_path = _write_markdown(top, args)
    console.print(f"[green]OK[/green] Wrote report: [cyan]{md_path}[/cyan]")
    return 0


# --------------------------------------------------------------------------- #
# Helpers                                                                     #
# --------------------------------------------------------------------------- #


def _score_all(
    reachable: list[dict],
    stocking_idx: dict,
    args: argparse.Namespace,
) -> list[dict]:
    """Score every (water, day) combination and return a flat list of picks.

    Each pick captures everything the renderer needs — the raw weather dict,
    each subscore, the human-readable reason, and the coordinates for the
    Google Maps link in the markdown report.
    """
    picks: list[dict] = []
    for i, w in enumerate(reachable, 1):
        forecast = weather.add_pressure_trend(
            weather.fetch_daily(w["lat"], w["lon"], days=args.days)
        )
        s_entry = stocking_idx.get(_waterbody_key(w["name"]))
        stock_sub = score.score_stocking(s_entry)
        travel_sub = score.score_travel(w["drive_minutes"], args.max_drive)
        for day in forecast:
            weather_sub = score.score_weather(day)
            total = score.score_total(stock_sub, weather_sub, travel_sub)
            picks.append({
                "date": day["date"],
                "water": w["name"],
                "kind": w["kind"],
                "county": w["county"],
                "drive_min": w["drive_minutes"],
                "drive_mi": w["drive_miles"],
                "species": w["species"],
                "lat": w["lat"],
                "lon": w["lon"],
                "score": total,
                "stocking_score": stock_sub.value,
                "weather_score": weather_sub.value,
                "travel_score": travel_sub.value,
                "reason": score.build_reason(weather_sub, stock_sub, travel_sub),
                "weather_raw": day,
            })
        if i % 10 == 0:
            console.print(f"  ...{i}/{len(reachable)} weather fetched")
    return picks


def _top_per_day(picks: list[dict], per_day: int) -> list[dict]:
    """Top-N picks for each day in the window, concatenated by date.

    Useful for trip planning when the user already has a specific day in
    mind ("what's the best option for Saturday?").
    """
    by_date: dict[str, list[dict]] = {}
    for p in picks:
        by_date.setdefault(p["date"], []).append(p)
    out: list[dict] = []
    for date_str in sorted(by_date):
        day_picks = sorted(by_date[date_str], key=lambda p: p["score"], reverse=True)[:per_day]
        out.extend(day_picks)
    return out


def _top_unique_spots(picks: list[dict], top_n: int) -> list[dict]:
    """One row per waterbody name+kind, keeping the best-scoring date.

    Same name in multiple counties (e.g. the Mohawk River passes through
    four of them) collapses to one row — the highest-scoring access point
    wins. Common pond names like "Long Pond" that *are* separate
    waterbodies in different counties will also collapse; that's an
    acceptable trade for not drowning the top list in near-duplicates.
    Use ``--allow-dup-spots`` to disable this collapsing.
    """
    best_by_water: dict[tuple, dict] = {}
    for p in picks:
        key = (p["water"].lower(), p["kind"])
        if key not in best_by_water or p["score"] > best_by_water[key]["score"]:
            best_by_water[key] = p
    return sorted(best_by_water.values(), key=lambda p: p["score"], reverse=True)[:top_n]


def _print_table(picks: Iterable[dict]) -> None:
    """Render a Rich table of the chosen picks to the terminal."""
    table = Table(title="Top fishing picks", show_lines=False)
    table.add_column("Date", style="cyan", no_wrap=True)
    table.add_column("Spot", style="bold")
    table.add_column("County")
    table.add_column("Drive", justify="right")
    table.add_column("Score", justify="right", style="green")
    table.add_column("Why")

    for p in picks:
        table.add_row(
            p["date"],
            f"{p['water']} ({p['kind']})",
            p["county"],
            f"{p['drive_min']:.0f} min",
            f"{p['score']:.0f}",
            p["reason"],
        )
    console.print(table)


def _write_markdown(picks: list[dict], args: argparse.Namespace) -> str:
    """Write the picks as a Markdown report under ``output/`` and return the path.

    Filename is ``fishing-YYYY-MM-DD.md`` keyed by today's date, so re-running
    on the same day overwrites; running on a new day produces a fresh file.
    """
    today = dt.date.today().isoformat()
    out_path = config.OUTPUT_DIR / f"fishing-{today}.md"
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    lines.append(f"# Fishing picks for {today}")
    lines.append("")
    mode = "top per day" if args.per_day else f"overall top {args.top}"
    lines.append(
        f"_Origin: **{config.ORIGIN_NAME}**. Window: next **{args.days} days**. "
        f"Drive cap: **{args.max_drive} min**. Mode: {mode}._"
    )
    lines.append("")
    lines.append("| Date | Spot | County | Drive | Score | Why |")
    lines.append("|---|---|---|---:|---:|---|")
    for p in picks:
        spot = f"{p['water']} ({p['kind']})"
        # A "|" in the reason would break the markdown table; escape it.
        why = p["reason"].replace("|", "\\|")
        lines.append(
            f"| {p['date']} | {spot} | {p['county']} | "
            f"{p['drive_min']:.0f} min ({p['drive_mi']:.0f} mi) | "
            f"{p['score']:.0f} | {why} |"
        )

    lines.append("")
    lines.append("## Detail")
    for p in picks:
        lines.append("")
        lines.append(f"### {p['date']} — {p['water']} ({p['kind']}), {p['county']} Co.")
        wr = p["weather_raw"]
        lines.append(
            f"- **Score:** {p['score']:.0f}  "
            f"(stocking {p['stocking_score']:.0f} / "
            f"weather {p['weather_score']:.0f} / "
            f"travel {p['travel_score']:.0f})"
        )
        lines.append(f"- **Drive:** {p['drive_min']:.0f} min ({p['drive_mi']:.0f} mi)")
        lines.append(
            f"- **Weather:** {wr['temp_min_f']:.0f}–{wr['temp_max_f']:.0f}°F, "
            f"wind {wr['wind_mean_mph']:.0f}/{wr['wind_max_mph']:.0f} mph, "
            f"clouds {wr['cloud_cover_mean']:.0f}%, "
            f"precip {wr['precip_total_in']:.2f}\" "
            f"(prob max {wr['precip_prob_max']:.0f}%), "
            f"pressure {wr['pressure_mean_hpa']:.0f} hPa "
            f"(24h Δ {wr.get('pressure_trend_24h', 0):+.1f})"
        )
        if p["species"]:
            lines.append(f"- **Species reported:** {p['species']}")
        lines.append(f"- **Map:** https://www.google.com/maps?q={p['lat']:.5f},{p['lon']:.5f}")
        lines.append(f"- **Reason:** {p['reason']}")

    lines.append("")
    lines.append("---")
    lines.append(
        "_Data: NY DEC (data.ny.gov), Open-Meteo, OSRM. "
        "Heuristic ranking — verify regs and conditions on the day._"
    )
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return str(out_path)


# --------------------------------------------------------------------------- #
# argparse wiring                                                             #
# --------------------------------------------------------------------------- #


def _build_parser() -> argparse.ArgumentParser:
    """Construct the argparse parser. Factored out so tests can exercise it."""
    parser = argparse.ArgumentParser(
        prog="fishny",
        description="Rank NY public fishing waters by stocking, weather, and drive time.",
    )
    parser.add_argument(
        "--version", action="version", version=f"fishny {__version__}"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ing = sub.add_parser(
        "ingest",
        help="Pull and cache the NY DEC datasets (run once, then refresh as desired).",
    )
    p_ing.set_defaults(func=cmd_ingest)

    p_rec = sub.add_parser(
        "recommend",
        help="Compute and print the top fishing recommendations; also writes a Markdown report.",
    )
    p_rec.add_argument(
        "--days", type=int, default=config.DEFAULT_FORECAST_DAYS,
        help="Forecast window in days (default 7).",
    )
    p_rec.add_argument(
        "--max-drive", type=int, default=config.DEFAULT_MAX_DRIVE_MIN,
        help="Max one-way drive in minutes (default 120).",
    )
    p_rec.add_argument(
        "--top", type=int, default=config.DEFAULT_TOP_N,
        help="Number of top picks to show in the default ranked mode (default 10).",
    )
    p_rec.add_argument(
        "--per-day", action="store_true",
        help="Show top picks per day instead of an overall ranked list.",
    )
    p_rec.add_argument(
        "--top-per-day", type=int, default=3,
        help="With --per-day, number of picks per day (default 3).",
    )
    p_rec.add_argument(
        "--allow-dup-spots", action="store_true",
        help="Allow the same waterbody on multiple dates in the ranked list.",
    )
    p_rec.set_defaults(func=cmd_recommend)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to the appropriate subcommand."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
