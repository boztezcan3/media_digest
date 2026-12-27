"""Minimal HTML renderer matching the nba_precap visual style."""

from __future__ import annotations

import html
from datetime import date
from typing import Any

CSS = """
:root{--bg:#0e1a2b;--panel:#16263c;--ink:#e9eef5;--mute:#8fa3bd;--accent:#ffb703;--pos:#52b788;--neg:#e07a5f;--line:#25395a}
@media(prefers-color-scheme:light){:root{--bg:#eef2f7;--panel:#fff;--ink:#0e1a2b;--mute:#566b87;--accent:#c47a00;--pos:#2d6a4f;--neg:#b5442b;--line:#d3dbe6}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Barlow,system-ui,sans-serif}
main{max-width:740px;margin:0 auto;padding:48px 20px 64px}
h1{font:700 44px/1 'Barlow Condensed',sans-serif;margin:0 0 6px}
.sub{color:var(--mute);margin:0 0 18px}
nav{display:flex;flex-wrap:wrap;gap:16px;align-items:center;margin:0 0 18px;font-size:15px}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 24px}
.tab{font:600 13px Barlow,sans-serif;letter-spacing:.03em;padding:4px 12px;border-radius:99px;border:1px solid var(--line);color:var(--mute)}
.tab.active{background:var(--accent);border-color:var(--accent);color:var(--bg)}
.tab.soon{opacity:.5}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
article{display:grid;grid-template-columns:44px 1fr auto;gap:16px;align-items:start;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:18px 20px;margin-bottom:12px}
.rank{font:700 34px/1 'Barlow Condensed',sans-serif;color:var(--mute);padding-top:2px}
article:first-of-type .rank{color:var(--accent)}
h2{font:700 28px/1.1 'Barlow Condensed',sans-serif;margin:0}
h2 a{color:var(--ink)}
h2 a:hover{color:var(--accent)}
.yr{color:var(--mute);font-weight:600;font-size:21px}
.meta{margin:3px 0 8px;color:var(--mute);font-size:14px}
.pills{display:flex;flex-wrap:wrap;gap:6px;list-style:none;margin:0 0 8px;padding:0}
.pills li{font-size:13px;border:1px solid var(--line);border-radius:99px;padding:1px 9px}
.pills li.pos{border-color:var(--pos);color:var(--pos)}
.pills li.neg{border-color:var(--neg);color:var(--neg)}
.ratings{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 10px;font-size:13px;color:var(--mute)}
.ratings span strong{color:var(--ink);font-weight:600}
.links{display:flex;flex-wrap:wrap;gap:8px 14px;font-size:13.5px;align-items:center}
.yt-list{margin:8px 0 0;padding:0;list-style:none;display:flex;flex-direction:column;gap:4px;font-size:13.5px}
.yt-list li{color:var(--mute)}
.yt-meta{color:var(--mute);font-size:12.5px}
.star{color:var(--accent);font-weight:700;margin-right:3px}
.score{text-align:center;min-width:66px}
.score b{display:block;font:700 40px/1 'Barlow Condensed',sans-serif;color:var(--accent)}
.score small{color:var(--mute);font-size:12px;display:block}
.score .adj{margin-top:4px;font-size:12px}
.score .adj.pos{color:var(--pos)}
.score .adj.neg{color:var(--neg)}
.empty{color:var(--mute)}
.past{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin-bottom:12px}
.past h3{font:700 24px/1.1 'Barlow Condensed',sans-serif;margin:0}
.past p{margin:4px 0 8px;color:var(--mute);font-size:14px}
.past ol{margin:0 0 4px;padding-left:20px;font-size:15px}
.tag{display:inline-block;font:600 11px Barlow,sans-serif;letter-spacing:.06em;text-transform:uppercase;color:var(--bg);background:var(--accent);border-radius:4px;padding:1px 6px;margin-left:8px;vertical-align:middle}
@media(max-width:520px){article{grid-template-columns:30px 1fr}.score{grid-column:2;text-align:left}.score b{display:inline;font-size:28px;margin-right:6px}.score small,.score .adj{display:inline}}
"""

RATING_ORDER = ("tomatoes", "popcorn", "letterboxd", "metacritic", "imdb")
ALL_TABS = [("movies", "Movies"), ("tv", "TV"), ("anime", "Anime"), ("manga", "Manga"), ("books", "Books")]


def _fmt_views(n: int) -> str:
    if not n or n <= 0:
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M views"
    if n >= 1_000:
        return f"{round(n / 1_000)}K views"
    return f"{n} views"


def _fmt_date(iso: str) -> str:
    if not iso:
        return ""
    try:
        return date.fromisoformat(iso[:10]).strftime("%b %-d, %Y")
    except ValueError:
        return iso


def _fmt_score(val: float) -> str:
    return f"{int(val)}" if float(val).is_integer() else f"{val:.1f}"


def _page(title: str, heading: str, sub: str, nav: str, body: str, show_tabs: bool = False) -> str:
    tabs_html = ""
    if show_tabs:
        chips = []
        for slug, label in ALL_TABS:
            if slug == "movies":
                chips.append(f'<span class="tab active">{html.escape(label)}</span>')
            else:
                chips.append(f'<span class="tab soon">{html.escape(label)}</span>')
        tabs_html = f'<div class="tabs">{"".join(chips)}</div>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><main>
<h1>{html.escape(heading)}</h1>
<p class="sub">{sub}</p>
<nav>{nav}</nav>
{tabs_html}
{body}
</main></body></html>"""


def _render_movie_card(rank: int, m: dict[str, Any]) -> str:
    sc = m["score"]
    adj_map = {a["label"]: a["delta"] for a in sc.get("adjustments", [])}
    genre_pills = []
    for g in m.get("genres", []):
        delta = adj_map.get(g)
        if delta and delta > 0:
            genre_pills.append(f'<li class="pos">{html.escape(g)} +{int(delta)}</li>')
        elif delta and delta < 0:
            genre_pills.append(f'<li class="neg">{html.escape(g)} {int(delta)}</li>')
        else:
            genre_pills.append(f"<li>{html.escape(g)}</li>")
    if m.get("is_biopic"):
        b_delta = adj_map.get("Biopic")
        if b_delta:
            genre_pills.append(f'<li class="neg">Biopic {int(b_delta)}</li>')
        else:
            genre_pills.append("<li>Biopic</li>")

    ratings_html = []
    for key in RATING_ORDER:
        r = (m.get("ratings") or {}).get(key)
        if r:
            ratings_html.append(f"<span>{html.escape(r['label'])} <strong>{html.escape(r['display'])}</strong></span>")

    links = [f'<a href="{html.escape(m["info_url"])}" target="_blank" rel="noopener">{html.escape(m["info_label"])}</a>']
    if not m.get("rt_url") and m.get("rt_search_url"):
        links.append(f'<a href="{html.escape(m["rt_search_url"])}" target="_blank" rel="noopener">RT Search</a>')
    elif m.get("rt_url") and m.get("tmdb_url"):
        links.append(f'<a href="{html.escape(m["tmdb_url"])}" target="_blank" rel="noopener">TMDb</a>')
    nyt = m.get("nyt")
    if nyt and nyt.get("url"):
        links.append(f'<a href="{html.escape(nyt["url"])}" target="_blank" rel="noopener">{html.escape(nyt["label"])}</a>')

    yt_block = ""
    videos = m.get("videos") or []
    if videos:
        rows = []
        for v in videos:
            star = '<span class="star" title="Subscribed channel">★</span>' if v.get("is_subscribed") else ""
            meta_parts = [p for p in [v.get("channel") or "", _fmt_views(v.get("view_count") or 0)] if p]
            meta_txt = f' <span class="yt-meta">· {html.escape(" · ".join(meta_parts))}</span>' if meta_parts else ""
            rows.append(
                f'<li>{star}<a href="{html.escape(v["url"])}" target="_blank" rel="noopener">'
                f'{html.escape(v["title"])}</a>{meta_txt}</li>'
            )
        yt_block = f'<ul class="yt-list">{"".join(rows)}</ul>'
    elif m.get("video_search_url"):
        links.append(
            f'<a href="{html.escape(m["video_search_url"])}" target="_blank" rel="noopener">YouTube Reviews</a>'
        )

    total = _fmt_score(sc["total_score"])
    adj = sc["adjustment"]
    adj_html = ""
    if adj > 0:
        adj_html = f'<small class="adj pos">+{_fmt_score(adj)} genre</small>'
    elif adj < 0:
        adj_html = f'<small class="adj neg">{_fmt_score(adj)} genre</small>'

    yr = f' <span class="yr">({html.escape(m["year"])})</span>' if m.get("year") else ""
    rel = _fmt_date(m.get("release_date", ""))
    meta_str = f"Released {rel}" if rel else ""
    if m.get("runtime"):
        meta_str = f"{meta_str} · {m['runtime']} min" if meta_str else f"{m['runtime']} min"

    return f"""<article>
<div class="rank">{rank}</div>
<div class="body">
<h2><a href="{html.escape(m['info_url'])}" target="_blank" rel="noopener">{html.escape(m['title'])}</a>{yr}</h2>
<p class="meta">{html.escape(meta_str)}</p>
<ul class="pills">{"".join(genre_pills)}</ul>
<div class="ratings">{"".join(ratings_html)}</div>
<div class="links">{" · ".join(links)}</div>
{yt_block}
</div>
<div class="score" aria-label="Score {total} out of 100"><b>{total}</b><small>score</small>{adj_html}</div>
</article>"""


def render_digest(
    movie_result: dict[str, Any],
    as_of: date,
    nav: str,
    heading: str = "Media Digest",
) -> str:
    items = movie_result.get("items") or []
    cards = "\n".join(_render_movie_card(i, m) for i, m in enumerate(items, 1))
    body = cards or "<p class='empty'>No movies matched in this window.</p>"
    window = html.escape(movie_result["window_label"])
    sub = (
        f"Top {len(items)} movies from {window} "
        f"(scored {movie_result['scored_count']} of {movie_result['candidates_checked']} candidates). "
        f"Built for {as_of.strftime('%b %-d, %Y')}."
    )
    return _page(heading, heading, sub, nav, body, show_tabs=True)


def render_past(entries: list[dict[str, Any]]) -> str:
    blocks = []
    for e in entries:
        titles = "".join(f"<li>{html.escape(it['title'])}</li>" for it in e.get("items") or [])
        badge = '<span class="tag">Custom</span>' if e.get("custom_date") else ""
        blocks.append(
            f"""<div class="past">
<h3><a href="archive/{html.escape(e['file'])}.html">{html.escape(e['label'])}</a>{badge}</h3>
<p>{html.escape(e['window_label'])}</p>
<ol>{titles}</ol>
</div>"""
        )
    body = "\n".join(blocks) or "<p class='empty'>No archived digests yet.</p>"
    return _page(
        "Past digests",
        "Past digests",
        "Every earlier edition, newest first.",
        '<a href="index.html">&larr; Latest</a>',
        body,
    )
