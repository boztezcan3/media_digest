"""CLI entrypoint for building the media_digest site."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from render import render_digest, render_past
from sources.movies import fetch_and_rank_movies


def load_config(path: str = "config.json") -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_archive(movie_result: dict, as_of: date, custom_date: bool) -> None:
    arch = Path("docs/archive")
    arch.mkdir(parents=True, exist_ok=True)
    stem = as_of.strftime("%Y-%m-%d")
    nav = '<a href="../index.html">&larr; Latest</a><a href="../past.html">All past digests</a>'
    heading = f"Media Digest — {as_of.strftime('%b %-d, %Y')}"
    (arch / f"{stem}.html").write_text(
        render_digest(movie_result, as_of, nav, heading=heading),
        encoding="utf-8",
    )
    meta = {
        "as_of": stem,
        "file": stem,
        "custom_date": custom_date,
        "label": as_of.strftime("%B %-d, %Y"),
        "window_start": movie_result["window_start"],
        "window_end": movie_result["window_end"],
        "window_label": movie_result["window_label"],
        "items": [
            {
                "title": m["title"],
                "year": m["year"],
                "score": m["score"]["total_score"],
                "genres": m["genres"],
                "info_url": m["info_url"],
                "nyt": m["nyt"],
                "videos": m["videos"],
            }
            for m in movie_result["items"]
        ],
    }
    (arch / f"{stem}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # Rebuild archive index (skip *-debug.json files)
    entries = []
    for p in arch.glob("*.json"):
        if p.name.endswith("-debug.json"):
            continue
        entries.append(json.loads(p.read_text(encoding="utf-8")))
    entries.sort(key=lambda e: e["as_of"], reverse=True)
    Path("docs/past.html").write_text(render_past(entries), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build monthly media_digest HTML pages.")
    ap.add_argument(
        "--date",
        dest="as_of",
        help="Build as of YYYY-MM-DD (looks at the prior 3 months, e.g. 2026-04-01 -> Jan 1 to Mar 31, 2026).",
    )
    ap.add_argument("--window-months", type=int, help="Override lookback window in months (default from config.json).")
    ap.add_argument(
        "--update-index",
        action="store_true",
        help="Also overwrite docs/index.html when running with --date.",
    )
    ap.add_argument("--skip-youtube", action="store_true", help="Skip YouTube API/RSS lookups for faster tuning.")
    ap.add_argument("--config", default="config.json", help="Path to config.json.")
    args = ap.parse_args()

    cfg = load_config(args.config)
    tz = ZoneInfo(cfg.get("timezone", "America/New_York"))
    if args.as_of:
        try:
            as_of = date.fromisoformat(args.as_of)
        except ValueError:
            sys.exit(f"Invalid --date '{args.as_of}'. Expected YYYY-MM-DD.")
        custom_date = True
    else:
        as_of = datetime.now(tz).date()
        custom_date = False

    movies_cfg = dict(cfg["categories"]["movies"])
    if args.window_months:
        movies_cfg["window_months"] = args.window_months

    result = fetch_and_rank_movies(as_of, movies_cfg, skip_youtube=args.skip_youtube)

    docs = Path("docs")
    docs.mkdir(parents=True, exist_ok=True)
    (docs / ".nojekyll").write_text("", encoding="utf-8")

    update_index = (not custom_date) or args.update_index
    if update_index:
        (docs / "index.html").write_text(
            render_digest(result, as_of, '<a href="past.html">Past digests &rarr;</a>'),
            encoding="utf-8",
        )
        debug_path = docs / "debug.json"
    else:
        arch = docs / "archive"
        arch.mkdir(parents=True, exist_ok=True)
        debug_path = arch / f"{as_of.strftime('%Y-%m-%d')}-debug.json"

    save_archive(result, as_of, custom_date=custom_date)

    debug_payload = {
        "as_of": as_of.isoformat(),
        "window_start": result["window_start"],
        "window_end": result["window_end"],
        "candidates_checked": result["candidates_checked"],
        "scored_count": result["scored_count"],
        "unscored": result["unscored"],
        "all_scored": [
            {
                "title": m["title"],
                "year": m["year"],
                "release_date": m["release_date"],
                "genres": m["genres"],
                "is_biopic": m["is_biopic"],
                "tmdb_votes": m["tmdb_votes"],
                "ratings": {k: v["score"] for k, v in m["ratings"].items()},
                "score": m["score"],
                "info_url": m["info_url"],
            }
            for m in result["all_scored"]
        ],
    }
    debug_path.write_text(json.dumps(debug_payload, indent=2), encoding="utf-8")

    print(
        f"movies: {result['window_label']} | "
        f"{result['candidates_checked']} candidates, {result['scored_count']} scored, "
        f"wrote top {len(result['items'])} "
        f"({'index + archive' if update_index else 'archive only'})"
    )


if __name__ == "__main__":
    main()
