from flask import Flask, render_template, request, redirect, url_for
import requests
from datetime import datetime, timedelta
import sqlite3
import base64
import time
import re

app = Flask(__name__)

API_KEY = "k7uiuEPjLw2JyolVv5V3DajVcipjf7qI"

SPOTIFY_CLIENT_ID = "55a757ca662041b9a37f0fef48ba8e7a"
SPOTIFY_CLIENT_SECRET = "5f1264fb876b4465b76b99306d4fd708"

DB_NAME = "events.db"

GENRES = [
    "Alternative", "Classical", "Country",
    "Jazz", "Metal", "Pop", "R&B", "Reggae", "Rock"
]

# ------------------------
# DB
# ------------------------
def init_db():
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS saved_events (
                id TEXT PRIMARY KEY,
                name TEXT,
                date TEXT,
                venue TEXT,
                url TEXT
            )
        """)

        # CACHE TABLE (IMPORTANT)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS spotify_cache (
                artist TEXT PRIMARY KEY,
                url TEXT
            )
        """)

init_db()


# ------------------------
# Spotify auth (cached token)
# ------------------------
spotify_token = None
token_expiry = 0


def get_spotify_token():
    global spotify_token, token_expiry

    if spotify_token and time.time() < token_expiry:
        return spotify_token

    auth = f"{SPOTIFY_CLIENT_ID}:{SPOTIFY_CLIENT_SECRET}"
    auth_b64 = base64.b64encode(auth.encode()).decode()

    res = requests.post(
        "https://accounts.spotify.com/api/token",
        headers={"Authorization": f"Basic {auth_b64}"},
        data={"grant_type": "client_credentials"}
    )

    data = res.json()
    spotify_token = data.get("access_token")
    token_expiry = time.time() + data.get("expires_in", 3600)

    return spotify_token


def spotify_headers():
    return {"Authorization": f"Bearer {get_spotify_token()}"}


# ------------------------
# SAFE REQUEST HELPER (FIXED ERROR)
# ------------------------
def safe_get_json(url, headers=None, params=None):
    try:
        res = requests.get(url, headers=headers, params=params, timeout=5)

        if res.status_code != 200:
            print("SPOTIFY HTTP ERROR:", res.status_code)
            return None

        if "application/json" not in res.headers.get("Content-Type", ""):
            print("SPOTIFY NON-JSON RESPONSE:", res.text[:100])
            return None

        return res.json()

    except Exception as e:
        print("REQUEST FAILED:", e)
        return None


# ------------------------
# CLEAN NAME
# ------------------------
def clean_name(name):
    return name.replace("(Live)", "").replace("&", " ").strip()


# ------------------------
# SPOTIFY CACHE LOOKUP (IMPORTANT)
# ------------------------
def get_cached_spotify(artist):
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT url FROM spotify_cache WHERE artist = ?",
            (artist,)
        ).fetchone()

    return row[0] if row else None


def save_cache(artist, url):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO spotify_cache VALUES (?, ?)",
            (artist, url)
        )


# ------------------------
# SPOTIFY LOOKUP (SAFE + CACHED)
# ------------------------
def get_artist_spotify_url(name):
    clean = clean_name(name)

    # 1. CHECK CACHE FIRST (VERY IMPORTANT)
    cached = get_cached_spotify(clean)
    if cached:
        return {"name": clean, "url": cached}

    # 2. API CALL
    data = safe_get_json(
        "https://api.spotify.com/v1/search",
        headers=spotify_headers(),
        params={
            "q": clean,
            "type": "artist",
            "limit": 1
        }
    )

    if not data:
        return None

    items = data.get("artists", {}).get("items", [])
    if not items:
        return None

    artist = items[0]
    url = artist["external_urls"]["spotify"]

    # 3. SAVE TO CACHE
    save_cache(clean, url)

    return {
        "name": artist["name"],
        "url": url
    }


# ------------------------
# HOME
# ------------------------
@app.route("/")
def search():
    return render_template("search.html", genres=GENRES)


# ------------------------
# RESULTS
# ------------------------
@app.route("/results/<genre>")
def results(genre):
    start = datetime.utcnow()
    end = start + timedelta(days=14)

    url = "https://app.ticketmaster.com/discovery/v2/events.json"

    base = {
        "apikey": API_KEY,
        "city": "Atlanta",
        "stateCode": "GA",
        "countryCode": "US",
        "startDateTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "size": 50,
        "sort": "date,asc"
    }

    genre_map = {
        "Alternative": ["alternative rock", "indie"],
        "Classical": ["classical", "orchestra"],
        "Country": ["country"],
        "Jazz": ["jazz"],
        "Metal": ["metal"],
        "Pop": ["pop"],
        "R&B": ["rnb", "soul"],
        "Reggae": ["reggae"],
        "Rock": ["rock"]
    }

    queries = genre_map.get(genre, [genre])

    events = []
    seen = set()

    for q in queries:
        params = base.copy()
        params["keyword"] = q

        try:
            data = requests.get(url, params=params, timeout=5).json()
        except:
            continue

        if "_embedded" not in data:
            continue

        for e in data["_embedded"]["events"]:
            try:
                eid = e["id"]
                if eid in seen:
                    continue
                seen.add(eid)

                venue = "Unknown"
                if e.get("_embedded", {}).get("venues"):
                    venue = e["_embedded"]["venues"][0].get("name", "Unknown")

                artists = []
                embedded = e.get("_embedded", {})
                if "attractions" in embedded:
                    for a in embedded["attractions"]:
                        if a.get("name"):
                            artists.append(a["name"])

                # ------------------------
                # SPOTIFY LINKS (SAFE + CACHED)
                # ------------------------
                artist_links = {}

                for artist in artists:
                    info = get_artist_spotify_url(artist)
                    if info:
                        artist_links[artist] = info["url"]

                    time.sleep(0.05)  # prevents rate limit

                events.append({
                    "id": eid,
                    "name": e.get("name", "Unknown Event"),
                    "date": e.get("dates", {}).get("start", {}).get("localDate", "TBA"),
                    "venue": venue,
                    "url": e.get("url", "#"),
                    "artists": artists,
                    "artist_links": artist_links
                })

            except:
                continue

    events.sort(key=lambda x: x["date"])

    return render_template("results.html", events=events, genre=genre)


# ------------------------
# SAVE
# ------------------------
@app.route("/save", methods=["POST"])
def save():
    with sqlite3.connect(DB_NAME) as conn:
        try:
            conn.execute("""
                INSERT INTO saved_events VALUES (?, ?, ?, ?, ?)
            """, (
                request.form["id"],
                request.form["name"],
                request.form["date"],
                request.form["venue"],
                request.form["url"]
            ))
        except sqlite3.IntegrityError:
            pass

    return redirect(url_for("saved"))


# ------------------------
# DELETE
# ------------------------
@app.route("/delete", methods=["POST"])
def delete():
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "DELETE FROM saved_events WHERE id = ?",
            (request.form["id"],)
        )

    return redirect(url_for("saved"))


# ------------------------
# SAVED
# ------------------------
@app.route("/saved")
def saved():
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("SELECT * FROM saved_events").fetchall()

    events = [
        {
            "id": r[0],
            "name": r[1],
            "date": r[2],
            "venue": r[3],
            "url": r[4],
            "artists": [],
            "artist_links": {}
        }
        for r in rows
    ]

    return render_template("saved.html", items=events)


if __name__ == "__main__":
    app.run(debug=False)