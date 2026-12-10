from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="AnimeValut Python API", version="1.0.0")

ANILIST_ENDPOINT = "https://graphql.anilist.co"
WATCHLIST_PATH = Path(os.environ.get("WATCHLIST_FILE", "watchlist.json"))

MEDIA_FIELDS = """
  id
  idMal
  isAdult
  type
  title { romaji english native }
  description(asHtml: false)
  coverImage { extraLarge large color }
  bannerImage
  format
  status
  episodes
  season
  seasonYear
  startDate { year month day }
  averageScore
  popularity
  genres
  studios(isMain: true) { nodes { name } }
  trailer { id site }
  siteUrl
  nextAiringEpisode { episode airingAt timeUntilAiring }
  externalLinks { site url }
"""


class WatchlistToggleRequest(BaseModel):
    anime: dict[str, Any]


def load_watchlist() -> list[dict[str, Any]]:
    if not WATCHLIST_PATH.exists():
        return []
    try:
        data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_watchlist(items: list[dict[str, Any]]) -> None:
    try:
        WATCHLIST_PATH.write_text(json.dumps(items, indent=2), encoding="utf-8")
    except OSError:
        # Fallback if filesystem is read-only (e.g., some serverless containers)
        pass


async def anilist_query(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = {"query": query, "variables": variables or {}}
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "AnimeValut-Python/1.0",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(ANILIST_ENDPOINT, json=payload, headers=headers)
        if response.status_code == 429:
            raise HTTPException(status_code=429, detail="AniList rate limit reached. Please retry shortly.")
        response.raise_for_status()
        body = response.json()
        if body.get("errors") and not body.get("data"):
            raise HTTPException(status_code=502, detail=body["errors"][0].get("message", "AniList error"))
        return body.get("data", {})


def get_week_bounds_utc(week_offset: int = 0) -> tuple[int, int]:
    now = datetime.now(timezone.utc)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(weeks=week_offset)
    sunday_end = monday + timedelta(days=7) - timedelta(seconds=1)
    return int(monday.timestamp()), int(sunday_end.timestamp())


@app.get("/api/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "AnimeValut"}


@app.get("/api/anime")
async def search_anime(
    page: int = Query(1, ge=1),
    per_page: int = Query(18, ge=1, le=50),
    search: Optional[str] = None,
    genre: Optional[str] = None,
    tag: Optional[str] = None,
    media_format: Optional[str] = None,
    status: Optional[str] = None,
    season: Optional[str] = None,
    season_year: Optional[int] = None,
    sort: str = "POPULARITY_DESC",
) -> dict[str, Any]:
    sort_list = ["SEARCH_MATCH", sort] if search else [sort]
    variables: dict[str, Any] = {
        "page": page,
        "perPage": per_page,
        "sort": sort_list,
    }
    if search:
        variables["search"] = search.strip()
    if genre:
        variables["genre_in"] = [genre]
    if tag:
        variables["tag_in"] = [tag]
    if media_format:
        variables["format"] = media_format
    if status:
        variables["status"] = status
    if season:
        variables["season"] = season
    if season_year:
        variables["seasonYear"] = season_year

    query = f"""
    query (
      $page: Int,$perPage: Int,
      $search: String,$genre_in: [String],
      $tag_in: [String],$format: MediaFormat,
      $status: MediaStatus,$season: MediaSeason,
      $seasonYear: Int,$sort: [MediaSort]
    ) {{
      Page(page: $page, perPage:$perPage) {{
        pageInfo {{ hasNextPage total }}
        media(
          type: ANIME,
          isAdult: false,
          search: $search,
          genre_in: $genre_in,
          tag_in: $tag_in,
          format: $format,
          status: $status,
          season: $season,
          seasonYear: $seasonYear,
          sort: $sort
        ) {{
          {MEDIA_FIELDS}
        }}
      }}
    }}
    """
    data = await anilist_query(query, variables)
    page_data = data.get("Page", {})
    return {
        "hasNextPage": page_data.get("pageInfo", {}).get("hasNextPage", False),
        "media": page_data.get("media", []),
    }


@app.get("/api/anime/{anime_id}")
async def get_anime_detail(anime_id: int) -> dict[str, Any]:
    query = f"""
    query ($id: Int) {{
      Media(id: $id, type: ANIME) {{
        {MEDIA_FIELDS}
        characters(sort: [ROLE, FAVOURITES_DESC], perPage: 12) {{
          edges {{
            role
            node {{
              id
              name {{ full native }}
              image {{ large medium }}
              favourites
              description(asHtml: false)
              gender
              age
              dateOfBirth {{ year month day }}
              siteUrl
            }}
            voiceActors(language: JAPANESE, sort: [RELEVANCE, ID]) {{
              id
              name {{ full }}
              image {{ medium }}
            }}
          }}
        }}
      }}
    }}
    """
    data = await anilist_query(query, {"id": anime_id})
    if not data.get("Media"):
        raise HTTPException(status_code=404, detail="Anime not found")
    return {"media": data["Media"]}


@app.get("/api/characters")
async def search_characters(
    page: int = Query(1, ge=1),
    per_page: int = Query(18, ge=1, le=50),
    search: Optional[str] = None,
) -> dict[str, Any]:
    sort_list = ["SEARCH_MATCH", "FAVOURITES_DESC"] if search else ["FAVOURITES_DESC"]
    variables: dict[str, Any] = {"page": page, "perPage": per_page, "sort": sort_list}
    if search:
        variables["search"] = search.strip()

    query = f"""
    query ($page: Int,$perPage: Int, $search: String,$sort: [CharacterSort]) {{
      Page(page: $page, perPage:$perPage) {{
        pageInfo {{ hasNextPage }}
        characters(search: $search, sort:$sort) {{
          id
          name {{ full native }}
          image {{ large medium }}
          favourites
          description(asHtml: false)
          gender
          age
          dateOfBirth {{ year month day }}
          siteUrl
          media(sort: [POPULARITY_DESC], perPage: 3) {{
            edges {{
              characterRole
              node {{
                {MEDIA_FIELDS}
              }}
            }}
          }}
        }}
      }}
    }}
    """
    data = await anilist_query(query, variables)
    page_data = data.get("Page", {})
    return {
        "hasNextPage": page_data.get("pageInfo", {}).get("hasNextPage", False),
        "characters": page_data.get("characters", []),
    }


@app.get("/api/characters/{character_id}")
async def get_character_detail(character_id: int) -> dict[str, Any]:
    query = f"""
    query ($id: Int) {{
      Character(id: $id) {{
        id
        name {{ full native alternative }}
        image {{ large }}
        favourites
        description(asHtml: false)
        age
        gender
        dateOfBirth {{ year month day }}
        siteUrl
        media(sort: [POPULARITY_DESC], perPage: 10) {{
          edges {{
            characterRole
            voiceActorRoles(sort: [RELEVANCE, ID]) {{
              voiceActor {{
                id
                name {{ full }}
                languageV2
              }}
            }}
            node {{
              {MEDIA_FIELDS}
            }}
          }}
        }}
      }}
    }}
    """
    data = await anilist_query(query, {"id": character_id})
    if not data.get("Character"):
        raise HTTPException(status_code=404, detail="Character not found")
    return {"character": data["Character"]}


@app.get("/api/schedule")
async def get_weekly_schedule(week_offset: int = Query(0, ge=-4, le=4)) -> dict[str, Any]:
    start_ts, end_ts = get_week_bounds_utc(week_offset)
    query = f"""
    query ($page: Int, $start: Int,$end: Int) {{
      Page(page: $page, perPage: 50) {{
        pageInfo {{ hasNextPage }}
        airingSchedules(airingAt_greater: $start, airingAt_lesser:$end, sort: [TIME]) {{
          id
          episode
          airingAt
          media {{
            {MEDIA_FIELDS}
          }}
        }}
      }}
    }}
    """
    schedules: list[dict[str, Any]] = []
    for page_num in (1, 2):
        data = await anilist_query(query, {"page": page_num, "start": start_ts, "end": end_ts})
        page_obj = data.get("Page", {})
        for row in page_obj.get("airingSchedules", []):
            media = row.get("media")
            if media and media.get("type") == "ANIME" and not media.get("isAdult"):
                schedules.append(row)
        if not page_obj.get("pageInfo", {}).get("hasNextPage"):
            break

    return {"start": start_ts, "end": end_ts, "schedules": schedules}


@app.get("/api/watchlist")
async def read_watchlist() -> dict[str, Any]:
    return {"items": load_watchlist()}


@app.post("/api/watchlist/toggle")
async def toggle_watchlist_item(payload: WatchlistToggleRequest) -> dict[str, Any]:
    anime_id = str(payload.anime.get("id", ""))
    if not anime_id:
        raise HTTPException(status_code=400, detail="Missing anime id")

    items = load_watchlist()
    existing_idx = next((i for i, item in enumerate(items) if str(item.get("id")) == anime_id), -1)
    if existing_idx >= 0:
        items.pop(existing_idx)
        saved = False
    else:
        items.insert(0, payload.anime)
        saved = True

    save_watchlist(items)
    return {"saved": saved, "items": items}


@app.delete("/api/watchlist")
async def clear_watchlist_items() -> dict[str, Any]:
    save_watchlist([])
    return {"items": []}


@app.get("/", response_class=HTMLResponse)
async def serve_frontend() -> HTMLResponse:
    return HTMLResponse(content=FRONTEND_HTML)


FRONTEND_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AnimeValut — Popular Anime, Release Calendar & Characters</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap" rel="stylesheet" />
  <style>
    :root {
      --bg-primary: #090b10;
      --bg-secondary: #111521;
      --bg-card: #161b2a;
      --bg-card-hover: #1e2538;
      --border: rgba(255, 255, 255, 0.08);
      --border-strong: rgba(255, 255, 255, 0.16);
      --text-primary: #f8fafc;
      --text-secondary: #94a3b8;
      --text-muted: #64748b;
      --accent: #ff5e3a;
      --accent-2: #8b5cf6;
      --accent-glow: rgba(255, 94, 58, 0.25);
      --gold: #fbbf24;
      --green: #10b981;
      --cyan: #38bdf8;
      --radius: 14px;
      --radius-sm: 8px;
      --shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
      --transition: 0.22s cubic-bezier(0.25, 0.8, 0.25, 1);
    }

    * { box-sizing: border-box; margin: 0; padding: 0; }
    html { scroll-behavior: smooth; }

    body {
      background-color: var(--bg-primary);
      color: var(--text-primary);
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      line-height: 1.6;
      min-height: 100vh;
      overflow-x: hidden;
    }

    h1, h2, h3, h4, .brand-logo {
      font-family: 'Plus Jakarta Sans', 'Inter', sans-serif;
    }

    a { color: inherit; text-decoration: none; }
    button { font-family: inherit; cursor: pointer; border: none; background: none; color: inherit; }

    .navbar {
      position: sticky;
      top: 0;
      z-index: 100;
      background: rgba(9, 11, 16, 0.86);
      backdrop-filter: blur(16px);
      border-bottom: 1px solid var(--border);
    }

    .nav-inner {
      max-width: 1380px;
      margin: 0 auto;
      padding: 0.8rem 1.4rem;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.85rem;
    }

    .brand-logo {
      display: flex;
      align-items: center;
      gap: 0.6rem;
      font-size: 1.3rem;
      font-weight: 800;
    }

    .brand-badge {
      width: 34px;
      height: 34px;
      border-radius: 10px;
      background: linear-gradient(135deg, var(--accent), var(--accent-2));
      display: grid;
      place-items: center;
    }

    .nav-links { display: flex; align-items: center; gap: 0.25rem; }

    .nav-btn {
      padding: 0.5rem 0.78rem;
      border-radius: var(--radius-sm);
      font-size: 0.87rem;
      font-weight: 500;
      color: var(--text-secondary);
      transition: var(--transition);
    }

    .nav-btn:hover, .nav-btn.active {
      color: #fff;
      background: rgba(255, 94, 58, 0.15);
    }

    .watchlist-count {
      background: var(--accent);
      color: #fff;
      font-size: 0.7rem;
      font-weight: 700;
      padding: 0.08rem 0.42rem;
      border-radius: 99px;
    }

    .container { max-width: 1380px; margin: 0 auto; padding: 1.5rem; }
    .view-section { display: none; }
    .view-section.active { display: block; }

    .hero {
      position: relative;
      border-radius: 22px;
      overflow: hidden;
      min-height: 390px;
      background: var(--bg-secondary);
      border: 1px solid var(--border);
      margin-bottom: 2rem;
      display: flex;
      align-items: flex-end;
    }

    .hero-bg {
      position: absolute;
      inset: 0;
      background-size: cover;
      background-position: center 25%;
      filter: blur(1px) brightness(0.45);
    }

    .hero-overlay {
      position: absolute;
      inset: 0;
      background: linear-gradient(90deg, #090b10 14%, rgba(9, 11, 16, 0.85) 55%, rgba(9, 11, 16, 0.35) 100%);
    }

    .hero-content { position: relative; z-index: 2; padding: 2.2rem; max-width: 720px; }
    .hero-title { font-size: clamp(1.8rem, 3.8vw, 2.7rem); font-weight: 800; margin-bottom: 0.6rem; }
    .hero-desc { color: #cbd5e1; margin-bottom: 1.2rem; }
    .hero-buttons { display: flex; flex-wrap: wrap; gap: 0.75rem; }

    .btn-primary {
      background: linear-gradient(135deg, var(--accent), #e11d48);
      color: #fff;
      font-weight: 600;
      padding: 0.68rem 1.25rem;
      border-radius: 10px;
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
    }

    .btn-secondary {
      background: rgba(255, 255, 255, 0.08);
      border: 1px solid var(--border-strong);
      color: #fff;
      font-weight: 600;
      padding: 0.68rem 1.15rem;
      border-radius: 10px;
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
    }

    .section-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin: 1.5rem 0 1rem;
    }

    .section-title { font-size: 1.35rem; font-weight: 700; }

    .anime-grid, .chars-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(195px, 1fr));
      gap: 1.15rem;
      margin-bottom: 2rem;
    }

    .anime-card, .char-card {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow: hidden;
      cursor: pointer;
      transition: var(--transition);
      display: flex;
      flex-direction: column;
    }

    .anime-card:hover, .char-card:hover {
      transform: translateY(-4px);
      background: var(--bg-card-hover);
      border-color: rgba(255, 94, 58, 0.45);
    }

    .poster-wrap { aspect-ratio: 3 / 4.2; position: relative; background: #121726; }
    .poster-img { width: 100%; height: 100%; object-fit: cover; display: block; }
    .card-body { padding: 0.85rem; display: flex; flex-direction: column; gap: 0.3rem; flex: 1; }
    .card-title { font-size: 0.95rem; font-weight: 700; }
    .card-meta { font-size: 0.78rem; color: var(--text-secondary); display: flex; justify-content: space-between; margin-top: auto; }

    .search-input {
      width: 100%;
      background: var(--bg-secondary);
      border: 1px solid var(--border-strong);
      border-radius: 12px;
      padding: 0.82rem 1rem;
      color: #fff;
      font-size: 0.95rem;
      margin-bottom: 1.25rem;
    }

    .schedule-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
      gap: 1rem;
    }

    .schedule-card {
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 0.85rem;
      display: flex;
      gap: 0.85rem;
      cursor: pointer;
    }

    .schedule-thumb { width: 70px; height: 96px; border-radius: 8px; object-fit: cover; }

    .modal-backdrop {
      position: fixed;
      inset: 0;
      z-index: 1000;
      background: rgba(5, 7, 11, 0.85);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 1rem;
    }

    .modal-backdrop.open { display: flex; }

    .modal-box {
      background: var(--bg-secondary);
      border: 1px solid var(--border-strong);
      border-radius: 18px;
      max-width: 820px;
      width: 100%;
      max-height: 88vh;
      overflow-y: auto;
      padding: 1
