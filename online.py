"""Optional TMDB enrichment. Existing matches are refreshed by ID."""
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def client(token):
    def get(path, **params):
        url = "https://api.themoviedb.org/3/" + path + "?" + urlencode(params)
        for attempt in range(3):
            time.sleep(.12)
            try:
                with urlopen(Request(url, headers={"Authorization": "Bearer " + token}),
                             timeout=20) as response:
                    return json.load(response)
            except HTTPError as e:
                if attempt == 2 or (e.code != 429 and e.code < 500):
                    raise
                delay = int(e.headers.get("Retry-After", 2**attempt))
                if delay > 60:
                    raise
                time.sleep(delay)
            except URLError:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
    return get


def normalized(text):
    return re.sub(r"[\W_]+", "", (text or "").casefold())


def match(get, w):
    movie = w["type"] == "movie"
    params = {"query": w["parsed_title"]}
    if w["year"]:
        params["primary_release_year" if movie else "first_air_date_year"] = w["year"]
    page = get("search/" + w["type"], **params)
    candidates = []
    for hit in page.get("results", []):
        date = hit.get("release_date" if movie else "first_air_date") or ""
        if w["year"] and date[:4] != str(w["year"]):
            continue
        if any(normalized(hit.get(k)) == normalized(w["parsed_title"])
               for k in ("title", "name", "original_title", "original_name")):
            candidates.append(hit["id"])
    if len(candidates) == 1 and (w["year"] or page.get("total_pages", 1) <= 1):
        return candidates[0]


def rating(d, movie):
    for r in (d.get("release_dates" if movie else "content_ratings") or {}).get("results", []):
        if r.get("iso_3166_1") == "US":
            if not movie:
                return r.get("rating")
            return next((v["certification"] for v in r.get("release_dates", [])
                         if v.get("certification")), None)


def details(db, get, w, mid):
    movie = w["type"] == "movie"
    extras = "credits,external_ids," + ("release_dates" if movie else "content_ratings")
    d = get(f"{w['type']}/{mid}", append_to_response=extras)
    if d.get("id") != mid:
        raise ValueError("Unexpected TMDB ID")
    credits = d.get("credits") or {}
    title = d.get("title" if movie else "name")
    date = d.get("release_date" if movie else "first_air_date")
    runtime = d.get("runtime" if movie else "episode_run_time")
    with db:
        db.execute("""UPDATE works SET tmdb_id=?, imdb_id=?,title=?,release_date=?,season_count=?,
           poster_path=?,backdrop_path=?,overview=?,genres=?,certification=?,runtime=?,credits=?,
           status='matched' WHERE id=?""",
           (mid, (d.get("external_ids") or {}).get("imdb_id") or d.get("imdb_id"), title, date,
            d.get("number_of_seasons"), d.get("poster_path"), d.get("backdrop_path"), d.get("overview"),
            json.dumps(d.get("genres") or []), rating(d, movie), json.dumps(runtime) if runtime else None,
            json.dumps({k: (credits.get(k) or [])[:10] for k in ("cast", "crew")}), w["id"]))
        if movie:
            db.execute("""UPDATE media_items SET tmdb_id=?,title=?,air_date=?,runtime=?,verified=1
                WHERE work_id=?""", (mid, title, date, runtime, w["id"]))


def season_info(db, get, wid, mid, sn, cached, refresh):
    if cached and not refresh:
        episodes = json.loads(cached)
    else:
        d = get(f"tv/{mid}/season/{sn}")
        episodes = d["episodes"]
        db.execute("""UPDATE seasons SET tmdb_id=?,title=?,poster_path=?,air_date=?,episodes_json=?
            WHERE work_id=? AND season_num=?""", (d.get("id"), d.get("name"), d.get("poster_path"),
            d.get("air_date"), json.dumps(episodes), wid, sn))
    db.execute("""UPDATE media_items SET verified=0,tmdb_id=NULL,title=NULL,air_date=NULL,
        still_path=NULL,overview=NULL,runtime=NULL WHERE work_id=? AND season_num=?""", (wid, sn))
    for e in episodes:
        db.execute("""UPDATE media_items SET verified=1,tmdb_id=?,title=?,air_date=?,still_path=?,
            overview=?,runtime=? WHERE work_id=? AND season_num=? AND episode_num=?""",
            (e.get("id"), e.get("name"), e.get("air_date"), e.get("still_path"), e.get("overview"),
             e.get("runtime"), wid, sn, e["episode_number"]))


def episode_people(db, get, wid, mid, sn, refresh, root, errors):
    from pathlib import Path
    rows = db.execute("""SELECT episode_num,item_tmdb_id,file_path FROM catalog
        WHERE work_id=? AND season_num=? AND verified=1 AND item_tmdb_id IS NOT NULL
        AND (? OR episode_cast IS NULL)""", (wid, sn, refresh))
    targets = {(r[0], r[1]) for r in rows if root is None or Path(r[2]).is_relative_to(root)}
    for number, eid in sorted(targets):
        try:
            data = get(f"tv/{mid}/season/{sn}/episode/{number}/credits")
            if data.get("id", eid) != eid or "cast" not in data:
                raise ValueError("Missing or mismatched credits")
            with db:
                db.execute("INSERT OR REPLACE INTO episode_credits VALUES(?,?,?)",
                           (eid, json.dumps(data.get("cast") or []),
                            json.dumps(data.get("guest_stars") or [])))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
                raise
            errors.append(f"TMDB {mid} S{sn:02}E{number:02} credits: {exc}")


def enrich(db, get, refresh=False, root=None):
    errors = []
    from pathlib import Path
    selected = {r[0] for r in db.execute("SELECT DISTINCT work_id,file_path FROM catalog")
                if root is None or Path(r[1]).is_relative_to(root)}
    for w in db.execute("SELECT * FROM works").fetchall():
        if w["id"] not in selected:
            continue
        wid = w["id"]
        try:
            mid = w["tmdb_id"] or match(get, w)
            if not mid:
                with db:
                    db.execute("UPDATE works SET status='review' WHERE id=?", (wid,))
                continue
            if not w["tmdb_id"] or refresh:
                details(db, get, w, mid)
            for s in db.execute("SELECT * FROM seasons WHERE work_id=?", (wid,)).fetchall():
                with db:
                    season_info(db, get, wid, mid, s["season_num"], s["episodes_json"], refresh)
                episode_people(db, get, wid, mid, s["season_num"], refresh, root, errors)
        except (OSError, ValueError, KeyError, TypeError) as e:
            errors.append(f"TMDB {w['parsed_title']}: {e}")
            if isinstance(e, HTTPError) and e.code in (401, 403, 429):
                break
    return errors
