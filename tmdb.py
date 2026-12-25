"""Checks the AI's movies against TMDB (The Movie Database).

An LLM can invent movies or get details wrong. Looking each one up catches
that, and gives us real posters, ratings, runtimes and streaming services.
Without a TMDB_TOKEN the app still works; cards just have less on them.
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import httpx

import database as db

API = "https://api.themoviedb.org/3"
POSTERS = "https://image.tmdb.org/t/p/w500"
LOGOS = "https://image.tmdb.org/t/p/w92"
REGION = os.environ.get("WATCH_REGION", "US")

if not os.environ.get("TMDB_TOKEN"):
    print("TMDB_TOKEN is not set in .env, so cards won't have real posters.")


def _get(path, **params):
    response = httpx.get(
        API + path, params=params, timeout=6,
        headers={"Authorization": f"Bearer {os.environ['TMDB_TOKEN']}"})
    response.raise_for_status()
    return response.json()


def _similar(a, b):
    a, b = (re.sub(r"[^\w]+", " ", text.lower()).strip() for text in (a, b))
    return SequenceMatcher(None, a, b).ratio()


def _best_match(movie, results):
    """Pick the search result with the right title and year, or None."""
    best, best_score = None, 0.75     # below this it's a different movie
    for result in results:
        year = int((result.get("release_date") or "0")[:4] or 0)
        # Release years can differ by one between countries.
        if movie["year"] and abs(year - movie["year"]) > 1:
            continue
        score = max(_similar(movie["title"], result.get("title") or ""),
                    _similar(movie["title"], result.get("original_title") or ""))
        if score > best_score:
            best, best_score = result, score
    return best


def _where_to_watch(full):
    """Services that have the movie in our region: streaming first, else rent/buy."""
    offers = full.get("watch/providers", {}).get("results", {}).get(REGION, {})
    groups = {
        "Stream": offers.get("flatrate", []) + offers.get("free", []) + offers.get("ads", []),
        "Rent or buy": offers.get("rent", []) + offers.get("buy", []),
    }
    for how, providers in groups.items():
        services = []
        for provider in providers:
            name = provider["provider_name"]
            # Skip repeats like "Netflix" then "Netflix Standard with Ads".
            if any(name.startswith(s["name"]) for s in services):
                continue
            logo = provider.get("logo_path")
            services.append({"name": name, "logo": LOGOS + logo if logo else None})
        if services:
            return {"how": how, "services": services[:4], "region": REGION}
    return {"how": None, "services": [], "region": REGION}


def _lookup(movie):
    """Return the movie with real details added, or None if it doesn't exist."""
    # "v2" ignores answers cached before we stored where to watch.
    key = f"v2|{movie['title'].lower()}|{movie['year']}|{REGION}"
    details = db.get_cached_movie(key)
    if details is None:
        try:
            match = _best_match(movie, _get("/search/movie", query=movie["title"])["results"])
            if match is None:
                return None
            full = _get(f"/movie/{match['id']}",
                        append_to_response="videos,watch/providers")
        except httpx.HTTPError as error:
            # TMDB being down shouldn't break recommendations.
            status = getattr(getattr(error, "response", None), "status_code", None)
            if status == 401:
                print("TMDB rejected the token. In .env, use the long 'API Read "
                      "Access Token', not the short 'API Key'.")
            else:
                print("TMDB lookup failed:", type(error).__name__, status or "")
            return movie
        trailer = next((v["key"] for v in full.get("videos", {}).get("results", [])
                        if v["site"] == "YouTube" and v["type"] == "Trailer"), None)
        details = {
            "title": full["title"],
            "year": int((full.get("release_date") or "0")[:4] or 0) or movie["year"],
            "poster": POSTERS + full["poster_path"] if full.get("poster_path") else None,
            "rating": round(full.get("vote_average") or 0, 1) or None,
            "runtime": full.get("runtime") or None,
            "watch": _where_to_watch(full),
            "trailer": f"https://www.youtube.com/watch?v={trailer}" if trailer else None,
        }
        db.cache_movie(key, details)
    return {**movie, **details}


def verify(movies):
    """Look up all movies at the same time and drop the ones that don't exist."""
    movies = [m.model_dump() for m in movies]
    if not os.environ.get("TMDB_TOKEN") or not movies:
        return movies
    with ThreadPoolExecutor(max_workers=6) as pool:
        return [m for m in pool.map(_lookup, movies) if m]
