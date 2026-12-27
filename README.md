# media_digest

Monthly digest of the top 10 releases from the previous 3 months. **Movies** are live first, with clean slots in `config.json` and `sources/` to add TV, Anime, Manga, and Books next.

## Setup

1. **Add repo secrets** (`Settings → Secrets and variables → Actions`):
   - `TMDB_API_KEY` *(required)* — free key from [themoviedb.org](https://www.themoviedb.org/settings/api) (either the v3 API Key or the v4 Read Access Token works).
   - `MDBLIST_API_KEY` *(required)* — free key from [mdblist.com](https://mdblist.com/preferences/) (supplies RT Critics, RT Popcornmeter, Letterboxd, Metacritic, and IMDb scores).
   - `YOUTUBE_API_KEY` *(recommended)* — YouTube Data API v3 key (same key used in `sm_digest`) to find and rank movie review videos. Without it, only free RSS checks on your subscribed channels and a YouTube search link are used.
   - `OMDB_API_KEY` *(optional fallback)* — fills missing RT Critics / Metacritic / IMDb scores if MDBList lacks them.
2. **Enable GitHub Pages**: `Settings → Pages → Source → GitHub Actions`.
3. **Run it**: `Actions → Build media digest → Run workflow`.
   - Leave `date` blank to build for today (and update the main page).
   - Pass a `date` like `2026-04-01` to build the top 10 from the prior 3 months (`Jan 1 – Mar 31, 2026`) and save it under `Past digests`.

After that it runs automatically on the 1st of every month at 12:00 UTC.

## Current Movie Scoring (`config.json`)

| Source | Weight |
|---|---|
| Rotten Tomatoes Critic (`tomatoes`) | 35% |
| Rotten Tomatoes Audience (`popcorn`) | 25% |
| Letterboxd (`letterboxd`) | 15% |
| Metacritic (`metacritic`) | 15% |
| IMDb (`imdb`) | 10% |

Missing sources are skipped and remaining weights are re-normalized automatically.

**Genre & tag adjustments** (capped at `±12` by default):
- `Science Fiction`: `+8`
- `Fantasy`: `+8`
- `Horror`: `-6`
- `Romance`: `-8`
- `Biopic` (detected via TMDb keywords): `-6`

**Filters:**
- US theatrical or digital/streaming releases (`release_types: [2, 3, 4]`)
- Excludes documentaries, concert films, and re-releases (`max_premiere_age_days: 540`)

**Review links:**
- **YouTube:** Prioritizes channels from `subscriptions.csv` (excluding `Priority = none`) via both free upload RSS feeds and YouTube search, then fills remaining slots with the most popular reviews. Uses ~1,001 quota units per run (well under the 10,000/day free limit).
- **NYT:** Checks the public NYT Movies RSS feed for a direct review link; for older movies or misses, links cleanly to an NYT Movies review search. (NYT is sunsetting its developer APIs on Jan 4, 2027, and a personal subscriber login cannot be used as an API.)

## Running locally

```bash
pip install -r requirements.txt
export TMDB_API_KEY=... MDBLIST_API_KEY=... YOUTUBE_API_KEY=...
python build.py
# Or for a specific date (Jan 1 - Mar 31, 2026):
python build.py --date 2026-04-01
# Skip YouTube while tuning weights:
python build.py --date 2026-04-01 --skip-youtube
```

`docs/debug.json` (or `docs/archive/YYYY-MM-DD-debug.json` for `--date` runs) contains the full candidate list and score breakdowns for tuning.
