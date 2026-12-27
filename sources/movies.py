"""Movie discovery, rating aggregation, scoring, NYT link, and YouTube review finder."""

from __future__ import annotations

import calendar
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import requests

TMDB_BASE = "https://api.themoviedb.org/3"
MDBLIST_BASE = "https://api.mdblist.com"
OMDB_BASE = "https://www.omdbapi.com/"
YT_BASE = "https://www.googleapis.com/youtube/v3"

SOURCE_ALIASES = {
    "tomatoes": ("tomatoes", "rottentomatoes", "rotten tomatoes"),
    "popcorn": (
        "popcorn",
        "tomatoesaudience",
        "audience",
        "tomatometerallaudience",
        "rotten tomatoes audience",
    ),
    "letterboxd": ("letterboxd",),
    "metacritic": ("metacritic", "metascore"),
    "imdb": ("imdb",),
}

SOURCE_SCALES = {
    "tomatoes": 100.0,
    "popcorn": 100.0,
    "letterboxd": 5.0,
    "metacritic": 100.0,
    "imdb": 10.0,
}

SOURCE_LABELS = {
    "tomatoes": "RT",
    "popcorn": "Popcorn",
    "letterboxd": "LB",
    "metacritic": "MC",
    "imdb": "IMDb",
}


def subtract_months(d: date, months: int) -> date:
    """Subtract calendar months from a date, clamping day to the month's length."""
    year = d.year
    month = d.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def compute_window(as_of: date, months: int = 3) -> tuple[date, date]:
    """Return inclusive [start, end] for the `months` preceding `as_of`.

    Example: as_of=2026-04-01, months=3 -> (2026-01-01, 2026-03-31).
    """
    start = subtract_months(as_of, months)
    end = as_of - timedelta(days=1)
    return start, end


def _normalize_text(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _title_matches(title: str, haystack: str) -> bool:
    norm_title = _normalize_text(title)
    norm_hay = _normalize_text(haystack)
    if not norm_title or not norm_hay:
        return False
    # Strip a leading article only for longer titles to avoid accidental matches
    pattern = rf"(?<!\w){re.escape(norm_title)}(?!\w)"
    if re.search(pattern, norm_hay):
        return True
    if norm_title.startswith("the ") and len(norm_title) >= 8:
        short = norm_title[4:]
        if re.search(rf"(?<!\w){re.escape(short)}(?!\w)", norm_hay):
            return True
    return False


def _parse_number(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s.upper() == "N/A":
        return None
    if "/" in s:
        s = s.split("/", 1)[0].strip()
    s = s.replace("%", "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _canonical_source(raw_source: str) -> str | None:
    key = (raw_source or "").strip().lower()
    for canonical, aliases in SOURCE_ALIASES.items():
        if key in aliases:
            return canonical
    return None


def format_display_score(source: str, raw_value: float | None, norm_score: float) -> str:
    if source in ("tomatoes", "popcorn"):
        return f"{round(norm_score)}%"
    if source == "metacritic":
        return f"{round(norm_score)}"
    if source == "letterboxd":
        val = raw_value if raw_value is not None else (norm_score / 20.0)
        return f"{val:.1f}"
    if source == "imdb":
        val = raw_value if raw_value is not None else (norm_score / 10.0)
        return f"{val:.1f}"
    return f"{round(norm_score)}"


def parse_mdblist_ratings(payload: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Parse an MDBList movie payload into normalized 0-100 ratings and optional RT URL."""
    scores: dict[str, dict[str, Any]] = {}
    rt_url: str | None = None
    for entry in payload.get("ratings") or []:
        canonical = _canonical_source(entry.get("source", ""))
        if not canonical:
            continue
        url = entry.get("url")
        if canonical == "tomatoes" and url and isinstance(url, str) and "rottentomatoes.com" in url:
            rt_url = url

        norm = _parse_number(entry.get("score"))
        val = _parse_number(entry.get("value"))
        if norm is None and val is not None:
            scale = SOURCE_SCALES[canonical]
            if 0 < val <= scale:
                norm = (val / scale) * 100.0
        if norm is None or norm <= 0 or norm > 100:
            continue
        # Keep the first valid score (e.g. avoid overwriting tomatoes with an alias)
        if canonical not in scores:
            scores[canonical] = {
                "score": round(norm, 1),
                "value": val,
                "votes": entry.get("votes"),
                "display": format_display_score(canonical, val, norm),
                "label": SOURCE_LABELS[canonical],
                "url": url,
            }
    return scores, rt_url


def parse_omdb_ratings(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Parse fallback OMDb ratings (RT critic, Metacritic, IMDb)."""
    out: dict[str, dict[str, Any]] = {}
    if payload.get("Response") == "False":
        return out
    for r in payload.get("Ratings") or []:
        src = (r.get("Source") or "").lower()
        val = _parse_number(r.get("Value"))
        if val is None or val <= 0:
            continue
        if "rotten tomatoes" in src:
            out["tomatoes"] = {
                "score": round(val, 1),
                "value": val,
                "votes": None,
                "display": format_display_score("tomatoes", val, val),
                "label": SOURCE_LABELS["tomatoes"],
            }
        elif "metacritic" in src:
            out["metacritic"] = {
                "score": round(val, 1),
                "value": val,
                "votes": None,
                "display": format_display_score("metacritic", val, val),
                "label": SOURCE_LABELS["metacritic"],
            }
    imdb_val = _parse_number(payload.get("imdbRating"))
    if imdb_val is not None and 0 < imdb_val <= 10:
        norm = imdb_val * 10.0
        out["imdb"] = {
            "score": round(norm, 1),
            "value": imdb_val,
            "votes": _parse_number(payload.get("imdbVotes")),
            "display": format_display_score("imdb", imdb_val, norm),
            "label": SOURCE_LABELS["imdb"],
        }
    return out


def score_movie(
    genres: list[str],
    is_biopic: bool,
    ratings: dict[str, dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, Any] | None:
    """Compute weighted base score (re-normalized for missing sources) + genre/biopic adjustments."""
    weights: dict[str, float] = cfg["weights"]
    min_sources = int(cfg.get("min_rating_sources", 1))

    available = [(k, float(w), float(ratings[k]["score"])) for k, w in weights.items() if k in ratings and w > 0]
    if len(available) < min_sources:
        return None

    total_w = sum(w for _, w, _ in available)
    base_score = sum(w * s for _, w, s in available) / total_w

    genre_adj_cfg: dict[str, float] = cfg.get("genre_adjustments", {})
    adjustments: list[dict[str, Any]] = []
    raw_adj = 0.0
    seen_genres = set()
    for g in genres:
        if g in seen_genres:
            continue
        seen_genres.add(g)
        if genre_adj_cfg.get(g):
            delta = float(genre_adj_cfg[g])
            raw_adj += delta
            adjustments.append({"label": g, "delta": delta})

    biopic_delta = float(cfg.get("biopic_adjustment", 0))
    if is_biopic and biopic_delta:
        raw_adj += biopic_delta
        adjustments.append({"label": "Biopic", "delta": biopic_delta})

    cap = cfg.get("genre_adjustment_cap")
    if cap is not None:
        cap_f = float(cap)
        applied_adj = max(-cap_f, min(cap_f, raw_adj))
    else:
        applied_adj = raw_adj

    final_score = max(0.0, min(100.0, base_score + applied_adj))
    return {
        "base_score": round(base_score, 1),
        "raw_adjustment": round(raw_adj, 1),
        "adjustment": round(applied_adj, 1),
        "adjustments": adjustments,
        "total_score": round(final_score, 1),
        "sources_used": [k for k, _, _ in available],
    }


def _keyword_names(details: dict[str, Any]) -> list[str]:
    kw_block = details.get("keywords") or {}
    items = kw_block.get("keywords") or kw_block.get("results") or []
    return [str(k.get("name", "")).strip().lower() for k in items if k.get("name")]


def _best_region_release_date(
    details: dict[str, Any],
    region: str,
    release_types: set[int],
    start: date,
    end: date,
) -> str:
    """Pick the earliest release date for `region` within [start, end] matching `release_types`."""
    candidates: list[str] = []
    for entry in (details.get("release_dates") or {}).get("results") or []:
        if entry.get("iso_3166_1") != region:
            continue
        for rd in entry.get("release_dates") or []:
            rtype = rd.get("type")
            raw_date = (rd.get("release_date") or "")[:10]
            if not raw_date or (release_types and rtype not in release_types):
                continue
            try:
                dt = date.fromisoformat(raw_date)
            except ValueError:
                continue
            if start <= dt <= end:
                candidates.append(raw_date)
    if candidates:
        return min(candidates)
    return (details.get("release_date") or "")[:10]


def classify_filters(
    details: dict[str, Any],
    end_date: date,
    cfg: dict[str, Any],
) -> tuple[bool, str | None, bool]:
    """Return (should_exclude, reason, is_biopic)."""
    genre_ids = {g.get("id") for g in details.get("genres") or []}
    genre_names = [g.get("name", "") for g in details.get("genres") or [] if g.get("name")]
    keywords = _keyword_names(details)

    excluded_ids = set(cfg.get("exclude_genre_ids", [99]))
    if genre_ids & excluded_ids or "Documentary" in genre_names:
        return True, "documentary", False

    concert_terms = [t.lower() for t in cfg.get("concert_keywords", [])]
    for kw in keywords:
        if any(term in kw for term in concert_terms):
            return True, "concert_film", False
        if kw == "concert" and "Music" in genre_names:
            return True, "concert_film", False

    max_age = cfg.get("max_premiere_age_days")
    primary = (details.get("release_date") or "")[:10]
    if max_age is not None and primary:
        try:
            prem_dt = date.fromisoformat(primary)
            if (end_date - prem_dt).days > int(max_age):
                return True, f"re_release (primary={primary})", False
        except ValueError:
            pass

    biopic_terms = [t.lower() for t in cfg.get("biopic_keywords", [])]
    is_biopic = any(any(term in kw for term in biopic_terms) for kw in keywords)
    return False, None, is_biopic


def _tmdb_get(session: requests.Session, path: str, token: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = dict(params or {})
    headers = {"Accept": "application/json"}
    # Support both TMDb v4 Bearer read token (JWT) and legacy v3 api_key
    if token.count(".") == 2 and token.startswith("ey"):
        headers["Authorization"] = f"Bearer {token}"
    else:
        params["api_key"] = token
    resp = session.get(f"{TMDB_BASE}{path}", params=params, headers=headers, timeout=20)
    resp.raise_for_status()
    return resp.json()


def discover_movies(
    session: requests.Session,
    tmdb_token: str,
    start: date,
    end: date,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Fetch candidate movies from TMDb released in [start, end] and enrich with details."""
    region = cfg.get("region", "US")
    release_types = cfg.get("release_types", [2, 3, 4])
    rtype_param = "|".join(str(x) for x in release_types)
    exclude_genres = ",".join(str(x) for x in cfg.get("exclude_genre_ids", [99]))
    min_votes = int(cfg.get("min_tmdb_votes", 20))
    pages = int(cfg.get("discover_pages", 6))
    max_candidates = int(cfg.get("max_candidates", 80))

    seen: dict[int, dict[str, Any]] = {}
    for page in range(1, pages + 1):
        params: dict[str, Any] = {
            "include_adult": "false",
            "include_video": "false",
            "language": "en-US",
            "region": region,
            "with_release_type": rtype_param,
            "release_date.gte": start.isoformat(),
            "release_date.lte": end.isoformat(),
            "vote_count.gte": min_votes,
            "sort_by": "popularity.desc",
            "page": page,
        }
        if exclude_genres:
            params["without_genres"] = exclude_genres
        data = _tmdb_get(session, "/discover/movie", tmdb_token, params)
        results = data.get("results") or []
        for r in results:
            mid = r.get("id")
            if mid and mid not in seen:
                seen[mid] = r
        if page >= int(data.get("total_pages", 1)) or not results:
            break

    ordered = sorted(seen.values(), key=lambda x: x.get("popularity", 0), reverse=True)[:max_candidates]
    rtype_set = set(release_types)
    enriched: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for item in ordered:
        mid = item["id"]
        try:
            details = _tmdb_get(
                session,
                f"/movie/{mid}",
                tmdb_token,
                {"append_to_response": "keywords,release_dates,external_ids"},
            )
        except Exception as e:
            print(f"warn: TMDb details failed for {mid}: {e}", file=sys.stderr)
            continue
        excluded, reason, is_biopic = classify_filters(details, end, cfg)
        if excluded:
            skipped.append({"title": details.get("title"), "tmdb_id": mid, "reason": reason})
            continue
        genres = [g["name"] for g in details.get("genres") or [] if g.get("name")]
        rel_date = _best_region_release_date(details, region, rtype_set, start, end)
        imdb_id = details.get("imdb_id") or (details.get("external_ids") or {}).get("imdb_id")
        enriched.append(
            {
                "tmdb_id": mid,
                "imdb_id": imdb_id,
                "title": details.get("title") or item.get("title") or "",
                "year": (details.get("release_date") or rel_date or "")[:4],
                "release_date": rel_date,
                "primary_release_date": (details.get("release_date") or "")[:10],
                "runtime": details.get("runtime"),
                "genres": genres,
                "is_biopic": is_biopic,
                "tmdb_votes": details.get("vote_count") or 0,
                "tmdb_score": details.get("vote_average") or 0,
                "popularity": details.get("popularity") or 0,
                "tmdb_url": f"https://www.themoviedb.org/movie/{mid}",
                "imdb_url": f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else None,
            }
        )
    if skipped:
        print(f"filtered out {len(skipped)} movie(s) (docs/concerts/re-releases)", file=sys.stderr)
    return enriched


def fetch_mdblist_batch(
    session: requests.Session,
    tmdb_ids: list[int],
    api_key: str,
) -> dict[int, dict[str, Any]]:
    """Fetch MDBList metadata/ratings by TMDb IDs, preferring batch POST then GET fallback."""
    results: dict[int, dict[str, Any]] = {}
    if not api_key or not tmdb_ids:
        return results

    for i in range(0, len(tmdb_ids), 100):
        chunk = tmdb_ids[i : i + 100]
        try:
            resp = session.post(
                f"{MDBLIST_BASE}/tmdb/movie/",
                params={"apikey": api_key},
                json={"ids": chunk},
                timeout=30,
            )
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, list):
                    for row in payload:
                        tid = (row.get("ids") or {}).get("tmdb") or row.get("tmdb_id")
                        if tid is not None:
                            results[int(tid)] = row
                    continue
        except Exception as e:
            print(f"warn: MDBList batch call failed, falling back to single GET: {e}", file=sys.stderr)

        for tid in chunk:
            try:
                resp = session.get(
                    f"{MDBLIST_BASE}/tmdb/movie/{tid}",
                    params={"apikey": api_key},
                    timeout=20,
                )
                if resp.status_code == 429:
                    print("warn: MDBList rate limit reached", file=sys.stderr)
                    return results
                if resp.status_code == 200:
                    results[int(tid)] = resp.json()
            except Exception as e:
                print(f"warn: MDBList lookup failed for tmdb={tid}: {e}", file=sys.stderr)
    return results


def fetch_omdb_ratings(session: requests.Session, imdb_id: str, api_key: str) -> dict[str, dict[str, Any]]:
    if not api_key or not imdb_id:
        return {}
    try:
        resp = session.get(OMDB_BASE, params={"i": imdb_id, "apikey": api_key}, timeout=15)
        if resp.status_code == 200:
            return parse_omdb_ratings(resp.json())
    except Exception as e:
        print(f"warn: OMDb lookup failed for {imdb_id}: {e}", file=sys.stderr)
    return {}


def fetch_nyt_rss_items(session: requests.Session, rss_url: str) -> list[dict[str, str]]:
    """Fetch public NYT Movies RSS entries (headlines + links only, no paywall scraping)."""
    items: list[dict[str, str]] = []
    try:
        resp = session.get(rss_url, timeout=15, headers={"User-Agent": "media-digest/1.0"})
        if resp.status_code != 200:
            return items
        root = ET.fromstring(resp.content)
        for el in root.findall(".//item"):
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            if title and link:
                items.append({"title": title, "link": link})
    except Exception as e:
        print(f"warn: NYT RSS fetch failed: {e}", file=sys.stderr)
    return items


def find_nyt_review_link(title: str, year: str, rss_items: list[dict[str, str]]) -> dict[str, Any]:
    """Match a direct NYT review URL from the public RSS feed, else return a clean search link."""
    # Prefer items that look like actual movie reviews
    fallback_match = None
    for item in rss_items:
        if not _title_matches(title, item["title"]):
            continue
        looks_review = "review" in item["title"].lower() or "review" in item["link"].lower()
        if looks_review:
            return {"url": item["link"], "label": "NYT Review", "is_direct": True}
        if fallback_match is None and "/movies/" in item["link"].lower():
            fallback_match = item["link"]
    if fallback_match:
        return {"url": fallback_match, "label": "NYT", "is_direct": True}
    q = quote_plus(f"{title} {year} review".strip())
    return {
        "url": f"https://www.nytimes.com/search?query={q}&sections=Movies",
        "label": "Search NYT",
        "is_direct": False,
    }


def load_subscriptions(csv_path: str | Path) -> dict[str, str]:
    """Return {channel_id: channel_title} for subscribed channels (excluding Priority == 'none')."""
    path = Path(csv_path)
    if not path.exists():
        return {}
    subs: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cid = (row.get("Channel Id") or "").strip()
            title = (row.get("Channel Title") or "").strip()
            priority = (row.get("Priority") or "").strip().lower()
            if cid.startswith("UC") and priority != "none":
                subs[cid] = title
    return subs


def _parse_iso_duration(iso_dur: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_dur or "")
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


def _fetch_channel_rss(channel_id: str, channel_title: str, timeout: int) -> list[dict[str, Any]]:
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    out: list[dict[str, Any]] = []
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": "media-digest/1.0"})
        if resp.status_code != 200:
            return out
        root = ET.fromstring(resp.content)
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
            "media": "http://search.yahoo.com/mrss/",
        }
        for entry in root.findall("atom:entry", ns):
            vid = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
            title = entry.findtext("atom:title", default="", namespaces=ns).strip()
            if vid and title:
                out.append(
                    {
                        "video_id": vid,
                        "title": title,
                        "channel_id": channel_id,
                        "channel": channel_title,
                        "is_subscribed": True,
                        "view_count": 0,
                        "duration_seconds": 0,
                        "url": f"https://www.youtube.com/watch?v={vid}",
                    }
                )
    except Exception:
        return out
    return out


def fetch_subscription_rss_videos(
    subs: dict[str, str],
    timeout: int = 6,
) -> list[dict[str, Any]]:
    """Fetch recent uploads from subscribed YouTube channels via free RSS (0 API quota)."""
    if not subs:
        return []
    entries: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(_fetch_channel_rss, cid, title, timeout) for cid, title in subs.items()]
        for fut in as_completed(futs):
            entries.extend(fut.result())
    return entries


def _is_excluded_video_title(title: str, exclude_terms: list[str]) -> bool:
    low = title.lower()
    return any(term in low for term in exclude_terms)


def select_review_videos(
    candidates: list[dict[str, Any]],
    movie_title: str,
    exclude_terms: list[str],
    min_duration: int,
    max_videos: int,
) -> list[dict[str, Any]]:
    """Filter, dedupe, prioritize subscribed channels, then rank by view count."""
    by_id: dict[str, dict[str, Any]] = {}
    for c in candidates:
        vid = c.get("video_id")
        title = c.get("title") or ""
        if not vid or not title:
            continue
        if _is_excluded_video_title(title, exclude_terms):
            continue
        if not _title_matches(movie_title, title):
            continue
        dur = int(c.get("duration_seconds") or 0)
        if dur > 0 and dur < min_duration:
            continue
        prev = by_id.get(vid)
        if prev is None or (c.get("view_count", 0) > prev.get("view_count", 0)):
            by_id[vid] = c

    ranked = sorted(
        by_id.values(),
        key=lambda v: (bool(v.get("is_subscribed")), int(v.get("view_count") or 0)),
        reverse=True,
    )
    chosen: list[dict[str, Any]] = []
    seen_channels: set[str] = set()
    for v in ranked:
        ch = v.get("channel_id") or v.get("channel") or ""
        if ch and ch in seen_channels:
            continue
        seen_channels.add(ch)
        chosen.append(v)
        if len(chosen) >= max_videos:
            break
    return chosen


def find_youtube_reviews(
    session: requests.Session,
    movies: list[dict[str, Any]],
    yt_api_key: str | None,
    yt_cfg: dict[str, Any],
    subs: dict[str, str],
    rss_videos: list[dict[str, Any]],
) -> None:
    """Attach up to `max_videos` YouTube review links to each movie in-place."""
    max_videos = int(yt_cfg.get("max_videos", 3))
    max_search = int(yt_cfg.get("max_search_results", 25))
    min_dur = int(yt_cfg.get("min_duration_seconds", 120))
    exclude_terms = [t.lower() for t in yt_cfg.get("exclude_title_terms", [])]

    all_candidates_by_movie: list[list[dict[str, Any]]] = []
    ids_to_enrich: set[str] = set()

    for m in movies:
        cands: list[dict[str, Any]] = []
        # 1. Free RSS matches from subscribed channels
        for rv in rss_videos:
            if _title_matches(m["title"], rv["title"]) and not _is_excluded_video_title(rv["title"], exclude_terms):
                cands.append(dict(rv))
                ids_to_enrich.add(rv["video_id"])

        # 2. One YouTube search.list per top movie
        if yt_api_key:
            q = f"{m['title']} {m['year']} movie review".strip()
            try:
                resp = session.get(
                    f"{YT_BASE}/search",
                    params={
                        "part": "snippet",
                        "q": q,
                        "type": "video",
                        "maxResults": max_search,
                        "order": "relevance",
                        "relevanceLanguage": "en",
                        "key": yt_api_key,
                    },
                    timeout=15,
                )
                if resp.status_code == 200:
                    for item in resp.json().get("items") or []:
                        vid = (item.get("id") or {}).get("videoId")
                        sn = item.get("snippet") or {}
                        cid = sn.get("channelId") or ""
                        if not vid:
                            continue
                        cands.append(
                            {
                                "video_id": vid,
                                "title": sn.get("title") or "",
                                "channel_id": cid,
                                "channel": sn.get("channelTitle") or "",
                                "is_subscribed": cid in subs,
                                "view_count": 0,
                                "duration_seconds": 0,
                                "url": f"https://www.youtube.com/watch?v={vid}",
                            }
                        )
                        ids_to_enrich.add(vid)
                else:
                    print(f"warn: YouTube search HTTP {resp.status_code} for {m['title']}", file=sys.stderr)
            except Exception as e:
                print(f"warn: YouTube search failed for {m['title']}: {e}", file=sys.stderr)

        all_candidates_by_movie.append(cands)

    # Batch-fetch view counts & durations in chunks of 50 (1 quota unit per chunk)
    stats_map: dict[str, tuple[int, int]] = {}
    if yt_api_key and ids_to_enrich:
        id_list = list(ids_to_enrich)
        for i in range(0, len(id_list), 50):
            chunk = id_list[i : i + 50]
            try:
                resp = session.get(
                    f"{YT_BASE}/videos",
                    params={
                        "part": "statistics,contentDetails",
                        "id": ",".join(chunk),
                        "key": yt_api_key,
                    },
                    timeout=15,
                )
                if resp.status_code == 200:
                    for item in resp.json().get("items") or []:
                        vid = item.get("id")
                        views = int((item.get("statistics") or {}).get("viewCount") or 0)
                        dur = _parse_iso_duration((item.get("contentDetails") or {}).get("duration") or "")
                        if vid:
                            stats_map[vid] = (views, dur)
            except Exception as e:
                print(f"warn: YouTube videos.list failed: {e}", file=sys.stderr)

    for m, cands in zip(movies, all_candidates_by_movie):
        for c in cands:
            if c["video_id"] in stats_map:
                views, dur = stats_map[c["video_id"]]
                c["view_count"] = views
                c["duration_seconds"] = dur
        m["videos"] = select_review_videos(cands, m["title"], exclude_terms, min_dur, max_videos)
        if not m["videos"]:
            q = quote_plus(f"{m['title']} {m['year']} movie review".strip())
            m["video_search_url"] = f"https://www.youtube.com/results?search_query={q}"


def fetch_and_rank_movies(
    as_of: date,
    cfg: dict[str, Any],
    *,
    skip_youtube: bool = False,
) -> dict[str, Any]:
    """Run the full movies pipeline for the window ending the day before `as_of`."""
    tmdb_token = os.environ.get("TMDB_API_KEY", "").strip()
    mdblist_key = os.environ.get("MDBLIST_API_KEY", "").strip()
    omdb_key = os.environ.get("OMDB_API_KEY", "").strip()
    yt_key = os.environ.get("YOUTUBE_API_KEY", "").strip()

    if not tmdb_token:
        raise RuntimeError("Missing TMDB_API_KEY environment variable.")
    if not mdblist_key and not omdb_key:
        raise RuntimeError("Missing MDBLIST_API_KEY (or fallback OMDB_API_KEY) environment variable.")

    months = int(cfg.get("window_months", 3))
    start, end = compute_window(as_of, months)
    top_n = int(cfg.get("top_n", 10))
    session = requests.Session()

    candidates = discover_movies(session, tmdb_token, start, end, cfg)
    mdb_map = fetch_mdblist_batch(session, [c["tmdb_id"] for c in candidates], mdblist_key)

    scored: list[dict[str, Any]] = []
    unscored: list[dict[str, Any]] = []

    for m in candidates:
        ratings: dict[str, dict[str, Any]] = {}
        rt_url: str | None = None
        if m["tmdb_id"] in mdb_map:
            ratings, rt_url = parse_mdblist_ratings(mdb_map[m["tmdb_id"]])
        # Fill any missing critic/IMDb ratings via OMDb fallback
        if (
            omdb_key
            and m.get("imdb_id")
            and not all(k in ratings for k in ("tomatoes", "metacritic", "imdb"))
        ):
            for k, v in fetch_omdb_ratings(session, m["imdb_id"], omdb_key).items():
                ratings.setdefault(k, v)

        score_info = score_movie(m["genres"], m["is_biopic"], ratings, cfg)
        if score_info is None:
            unscored.append({"title": m["title"], "tmdb_id": m["tmdb_id"], "sources_found": list(ratings.keys())})
            continue

        if rt_url:
            info_url = rt_url
            info_label = "Rotten Tomatoes"
        else:
            info_url = m["tmdb_url"]
            info_label = "TMDb"

        rt_search_url = f"https://www.rottentomatoes.com/search?search={quote_plus(m['title'])}"
        scored.append(
            {
                **m,
                "ratings": ratings,
                "score": score_info,
                "info_url": info_url,
                "info_label": info_label,
                "rt_url": rt_url,
                "rt_search_url": rt_search_url,
                "videos": [],
                "nyt": None,
            }
        )

    scored.sort(
        key=lambda x: (
            x["score"]["total_score"],
            x["score"]["base_score"],
            x["tmdb_votes"],
        ),
        reverse=True,
    )
    top = scored[:top_n]

    # Attach NYT review links for the top picks
    nyt_cfg = cfg.get("nyt") or {}
    if nyt_cfg.get("enabled", True):
        rss_items = fetch_nyt_rss_items(session, nyt_cfg.get("rss_url", ""))
        for m in top:
            m["nyt"] = find_nyt_review_link(m["title"], m["year"], rss_items)

    # Attach YouTube review videos for the top picks
    yt_cfg = cfg.get("youtube") or {}
    if yt_cfg.get("enabled", True) and not skip_youtube:
        subs = load_subscriptions(yt_cfg.get("subscriptions_csv", "subscriptions.csv"))
        rss_videos = (
            fetch_subscription_rss_videos(subs, int(yt_cfg.get("rss_timeout_seconds", 6)))
            if yt_cfg.get("check_subscriptions_rss", True)
            else []
        )
        find_youtube_reviews(session, top, yt_key or None, yt_cfg, subs, rss_videos)

    window_label = f"{start.strftime('%b %-d, %Y')} to {end.strftime('%b %-d, %Y')}"
    return {
        "category": "movies",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "window_label": window_label,
        "candidates_checked": len(candidates),
        "scored_count": len(scored),
        "unscored": unscored,
        "all_scored": scored,
        "items": top,
    }
