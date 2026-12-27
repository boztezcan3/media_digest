"""Unit tests for media_digest movie scoring, filtering, parsing, and rendering."""

from __future__ import annotations

import json
import sys
import types
import unittest
from datetime import date
from pathlib import Path

try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    stub = types.ModuleType("requests")
    stub.Session = object
    stub.get = lambda *a, **kw: None
    sys.modules["requests"] = stub

from render import render_digest, render_past
from sources.movies import (
    classify_filters,
    compute_window,
    find_nyt_review_link,
    load_subscriptions,
    parse_mdblist_ratings,
    parse_omdb_ratings,
    score_movie,
    select_review_videos,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestMoviesPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = json.loads((REPO_ROOT / "config.json").read_text(encoding="utf-8"))["categories"]["movies"]

    def test_compute_window_april_first(self) -> None:
        start, end = compute_window(date(2026, 4, 1), 3)
        self.assertEqual(start, date(2026, 1, 1))
        self.assertEqual(end, date(2026, 3, 31))

    def test_compute_window_clamps_month_end(self) -> None:
        start, end = compute_window(date(2026, 5, 31), 3)
        self.assertEqual(start, date(2026, 2, 28))
        self.assertEqual(end, date(2026, 5, 30))

    def test_parse_mdblist_ratings_and_rt_url(self) -> None:
        payload = {
            "ratings": [
                {"source": "tomatoes", "value": 92, "score": 92, "url": "https://www.rottentomatoes.com/m/example"},
                {"source": "popcorn", "value": 88, "score": 88, "url": None},
                {"source": "letterboxd", "value": 4.2, "score": None, "url": None},
                {"source": "metacritic", "value": 80, "score": 80, "url": None},
                {"source": "imdb", "value": 8.0, "score": None, "url": None},
            ]
        }
        scores, rt_url = parse_mdblist_ratings(payload)
        self.assertEqual(rt_url, "https://www.rottentomatoes.com/m/example")
        self.assertEqual(scores["tomatoes"]["score"], 92.0)
        self.assertEqual(scores["popcorn"]["score"], 88.0)
        self.assertEqual(scores["letterboxd"]["score"], 84.0)
        self.assertEqual(scores["letterboxd"]["display"], "4.2")
        self.assertEqual(scores["metacritic"]["score"], 80.0)
        self.assertEqual(scores["imdb"]["score"], 80.0)
        self.assertEqual(scores["imdb"]["display"], "8.0")

    def test_parse_mdblist_audience_alias(self) -> None:
        payload = {"ratings": [{"source": "tomatoesaudience", "value": "77%", "score": None}]}
        scores, _ = parse_mdblist_ratings(payload)
        self.assertEqual(scores["popcorn"]["score"], 77.0)

    def test_parse_omdb_ratings(self) -> None:
        payload = {
            "Response": "True",
            "Ratings": [
                {"Source": "Rotten Tomatoes", "Value": "85%"},
                {"Source": "Metacritic", "Value": "74/100"},
            ],
            "imdbRating": "7.8",
            "imdbVotes": "12,345",
        }
        out = parse_omdb_ratings(payload)
        self.assertEqual(out["tomatoes"]["score"], 85.0)
        self.assertEqual(out["metacritic"]["score"], 74.0)
        self.assertEqual(out["imdb"]["score"], 78.0)

    def test_score_movie_exact_weights_and_cap(self) -> None:
        ratings = {
            "tomatoes": {"score": 90.0},
            "popcorn": {"score": 80.0},
            "letterboxd": {"score": 80.0},
            "metacritic": {"score": 80.0},
            "imdb": {"score": 80.0},
        }
        # Expected base: 0.35*90 + 0.65*80 = 31.5 + 52.0 = 83.5
        sc = score_movie(["Science Fiction", "Fantasy"], False, ratings, self.cfg)
        self.assertIsNotNone(sc)
        self.assertEqual(sc["base_score"], 83.5)
        self.assertEqual(sc["raw_adjustment"], 16.0)
        self.assertEqual(sc["adjustment"], 12.0)  # capped at +12
        self.assertEqual(sc["total_score"], 95.5)

    def test_score_movie_missing_source_renormalizes_and_biopic(self) -> None:
        ratings = {
            "tomatoes": {"score": 90.0},
            "metacritic": {"score": 70.0},
        }
        # Weights 0.35 and 0.15 -> normalized 0.70 and 0.30 -> 63 + 21 = 84.0
        sc = score_movie(["Drama", "Romance"], True, ratings, self.cfg)
        self.assertIsNotNone(sc)
        self.assertEqual(sc["base_score"], 84.0)
        self.assertEqual(sc["adjustment"], -12.0)  # -8 Romance + -6 Biopic = -14, capped at -12
        self.assertEqual(sc["total_score"], 72.0)

    def test_classify_filters(self) -> None:
        end = date(2026, 3, 31)
        doc = {"genres": [{"id": 99, "name": "Documentary"}], "release_date": "2026-02-01", "keywords": {"keywords": []}}
        self.assertEqual(classify_filters(doc, end, self.cfg)[:2], (True, "documentary"))

        concert = {
            "genres": [{"id": 10402, "name": "Music"}],
            "release_date": "2026-02-01",
            "keywords": {"keywords": [{"name": "concert film"}]},
        }
        self.assertEqual(classify_filters(concert, end, self.cfg)[:2], (True, "concert_film"))

        rerelease = {
            "genres": [{"id": 18, "name": "Drama"}],
            "release_date": "2010-05-01",
            "keywords": {"keywords": []},
        }
        excluded, reason, _ = classify_filters(rerelease, end, self.cfg)
        self.assertTrue(excluded)
        self.assertTrue(reason.startswith("re_release"))

        biopic = {
            "genres": [{"id": 18, "name": "Drama"}],
            "release_date": "2025-09-10",  # festival premiere ~200 days ago -> kept
            "keywords": {"keywords": [{"name": "biography"}]},
        }
        self.assertEqual(classify_filters(biopic, end, self.cfg), (False, None, True))

    def test_load_subscriptions(self) -> None:
        subs = load_subscriptions(REPO_ROOT / "subscriptions.csv")
        self.assertGreater(len(subs), 90)
        self.assertIn("UCJkMlOu7faDgqh4PfzbpLdg", subs)  # Nerdwriter1
        self.assertNotIn("UCPaNyY2VLsUD5qzlgOgkCVA", subs)  # Luka Dončić (Priority=none)

    def test_select_review_videos_prioritizes_subs_and_filters(self) -> None:
        cands = [
            {
                "video_id": "v1",
                "title": "Dune Messiah Official Trailer",
                "channel_id": "c_big",
                "channel": "Studio",
                "is_subscribed": False,
                "view_count": 9_000_000,
                "duration_seconds": 180,
                "url": "https://youtu.be/v1",
            },
            {
                "video_id": "v2",
                "title": "Dune Messiah Review — A Masterpiece?",
                "channel_id": "c_pop1",
                "channel": "PopCritic1",
                "is_subscribed": False,
                "view_count": 500_000,
                "duration_seconds": 700,
                "url": "https://youtu.be/v2",
            },
            {
                "video_id": "v3",
                "title": "Why Dune Messiah Works (Review)",
                "channel_id": "c_sub",
                "channel": "Nerdwriter1",
                "is_subscribed": True,
                "view_count": 50_000,
                "duration_seconds": 600,
                "url": "https://youtu.be/v3",
            },
            {
                "video_id": "v4",
                "title": "Dune Messiah Short Reaction",
                "channel_id": "c_short",
                "channel": "ShortsGuy",
                "is_subscribed": False,
                "view_count": 800_000,
                "duration_seconds": 45,
                "url": "https://youtu.be/v4",
            },
            {
                "video_id": "v5",
                "title": "Dune Messiah Review",
                "channel_id": "c_pop2",
                "channel": "PopCritic2",
                "is_subscribed": False,
                "view_count": 200_000,
                "duration_seconds": 500,
                "url": "https://youtu.be/v5",
            },
            {
                "video_id": "v6",
                "title": "Dune Messiah Second Video",
                "channel_id": "c_sub",
                "channel": "Nerdwriter1",
                "is_subscribed": True,
                "view_count": 90_000,
                "duration_seconds": 500,
                "url": "https://youtu.be/v6",
            },
        ]
        chosen = select_review_videos(
            cands,
            "Dune Messiah",
            self.cfg["youtube"]["exclude_title_terms"],
            120,
            3,
        )
        # First: higher-viewed video from subscribed channel (v6), then v2, then v5
        self.assertEqual([v["video_id"] for v in chosen], ["v6", "v2", "v5"])

    def test_find_nyt_review_link(self) -> None:
        rss = [
            {
                "title": "Where Do Films Go? A Weekend Essay",
                "link": "https://www.nytimes.com/2026/03/01/movies/where-essay.html",
            },
            {
                "title": "'Starlight' Review: Sci-Fi Worth Seeing",
                "link": "https://www.nytimes.com/2026/03/10/movies/starlight-review.html",
            },
        ]
        her = find_nyt_review_link("Her", "2026", rss)
        self.assertFalse(her["is_direct"])
        self.assertEqual(her["label"], "Search NYT")

        star = find_nyt_review_link("Starlight", "2026", rss)
        self.assertTrue(star["is_direct"])
        self.assertEqual(star["label"], "NYT Review")

    def test_render_digest_and_past(self) -> None:
        sample = {
            "window_label": "Jan 1, 2026 to Mar 31, 2026",
            "candidates_checked": 42,
            "scored_count": 30,
            "items": [
                {
                    "title": "Test & <Film>",
                    "year": "2026",
                    "release_date": "2026-02-14",
                    "runtime": 128,
                    "genres": ["Science Fiction", "Drama"],
                    "is_biopic": False,
                    "ratings": {
                        "tomatoes": {"label": "RT", "display": "94%", "score": 94.0},
                        "popcorn": {"label": "Popcorn", "display": "88%", "score": 88.0},
                    },
                    "score": {
                        "total_score": 96.4,
                        "base_score": 88.4,
                        "adjustment": 8.0,
                        "adjustments": [{"label": "Science Fiction", "delta": 8.0}],
                    },
                    "info_url": "https://www.rottentomatoes.com/m/test_film",
                    "info_label": "Rotten Tomatoes",
                    "rt_url": "https://www.rottentomatoes.com/m/test_film",
                    "tmdb_url": "https://www.themoviedb.org/movie/1",
                    "nyt": {"url": "https://www.nytimes.com/search?query=test", "label": "Search NYT", "is_direct": False},
                    "videos": [
                        {
                            "url": "https://www.youtube.com/watch?v=abc",
                            "title": "Test Film Review",
                            "channel": "Nerdwriter1",
                            "is_subscribed": True,
                            "view_count": 125_000,
                        }
                    ],
                }
            ],
        }
        page = render_digest(sample, date(2026, 4, 1), '<a href="past.html">Past digests</a>')
        self.assertIn("Test &amp; &lt;Film&gt;", page)
        self.assertIn("Science Fiction +8", page)
        self.assertIn("Search NYT", page)
        self.assertIn("125K views", page)
        self.assertIn("★", page)

        past = render_past(
            [
                {
                    "file": "2026-04-01",
                    "label": "April 1, 2026",
                    "window_label": "Jan 1, 2026 to Mar 31, 2026",
                    "custom_date": True,
                    "items": [{"title": "Test & <Film>"}],
                }
            ]
        )
        self.assertIn("archive/2026-04-01.html", past)
        self.assertIn("Custom", past)


if __name__ == "__main__":
    unittest.main()
