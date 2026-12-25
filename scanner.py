"""Run python scanner.py --help for command-line options."""
import argparse
import json
import os
import shutil
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import escape
from pathlib import Path

import local
import online
import previews


def people(entries):
    return [{"name": person["name"], "character": person.get("character"),
             "tmdb_id": person.get("id")} for person in entries if person.get("name")]


def cast_html(r):
    lines = []
    for key, label in (("cast", "Series cast" if r["type"] == "tv" else "Movie cast"),
                       ("episode_cast", "Episode cast"), ("guest_stars", "Guest stars")):
        if r[key]:
            names = [p["name"] + (" as " + p["character"] if p["character"] else "")
                     for p in r[key]]
            lines.append(f"<p><strong>{label}</strong> · {escape(', '.join(names))}</p>")
    return "".join(lines)


def export_rows(db, directory):
    # Stream the full JSON export even when the browser report is disabled.
    temp = directory / "catalog.json.tmp"
    with temp.open("w", encoding="utf8") as out:
        out.write("[")
        query = "SELECT * FROM catalog ORDER BY title COLLATE NOCASE,work_id,season_num,episode_num,file_path"
        for idx, row in enumerate(db.execute(query)):
            r = dict(row)
            r["cast"] = people(json.loads(r["credits"] or "{}").get("cast") or [])
            for key in ("episode_cast", "guest_stars"):
                r[key] = people(json.loads(r[key] or "[]"))
            for table, key in (("media_streams", "streams"), ("chapters", "chapters")):
                r[key] = [dict(x) for x in db.execute(
                    f"SELECT * FROM {table} WHERE media_file_id=?", (r["id"],))]
            if idx:
                out.write(",")
            out.write("\n")
            json.dump(r, out, ensure_ascii=False)
            yield r
        out.write("\n]\n")
    temp.replace(directory / "catalog.json")


def report(db, directory, errors, html_enabled=True):
    cards = []
    files = set()
    for r in export_rows(db, directory):
        if not html_enabled:
            continue
        files.add(r["file_path"])
        label = r["title"]
        if r["year"]:
            label += f" ({r['year']})"
        if r["type"] == "tv":
            label += f" · {r['episode_order']} " + (r["episode_title"] or "")
        status = r["status"]
        if r["type"] == "tv" and status == "matched" and not r["verified"]:
            status = "check episode"
        video = next((s for s in r["streams"] if s["stream_type"] == "video"), None)
        specs = f"{video['codec']} · {video['width']}×{video['height']} · {r['duration_sec']} s" if video else "Video details unavailable"
        art = ""
        for key in ("poster","backdrop","still"):
            path = r[key+"_path"]
            if path:
                art += f'<a href="https://image.tmdb.org/t/p/original/{escape(path.lstrip("/"))}">{key}</a> '
        if r["trickplay_vtt_path"]:
            art += '<a href="' + escape(Path(r["trickplay_vtt_path"]).as_uri()) + '">Preview index</a>'
        cards.append(f"""<article><small>{escape(status.upper())}</small><h2>{escape(label)}</h2>
          {cast_html(r)}<b>{escape(specs)}</b><p>{escape(r['file_path'])}</p>{art}
          <details><summary>Metadata and tracks</summary><pre>{escape(json.dumps(r,indent=2,ensure_ascii=False))}</pre></details></article>""")
    if not html_enabled:
        return
    warnings = "".join(f"<p>{escape(e)}</p>" for e in errors)
    html = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <title>Media library</title><style>
    body{background:#f3f5f7;color:#16253b;font:16px system-ui;margin:5% auto;width:min(94%,940px)}
    article,input{background:white;border:1px solid #dbe1ea;border-radius:12px;padding:20px;margin:12px 0}
    input{width:100%;box-sizing:border-box;font:inherit}small{float:right;color:#17645e;font-weight:bold}
    h2{font-size:20px;margin:0 0 8px}p,pre{overflow-wrap:anywhere;white-space:pre-wrap}p{color:#52637a}
    a,summary{color:#1556a1;cursor:pointer;margin-right:12px}details{margin-top:14px}
    </style><h1>Media library</h1>""" + f"{len(files)} files · {len(cards)} catalog entries" + warnings + """
    <input type=search placeholder="Search by title, episode, actor, character or codec" aria-label="Filter catalog">
    """ + "".join(cards) + """<script>
    document.querySelector('input').oninput=e=>document.querySelectorAll('article').forEach(
      a=>a.hidden=!a.textContent.toLowerCase().includes(e.target.value.toLowerCase()))
    </script><footer>This product uses the TMDB API but is not endorsed or certified by TMDB.</footer>"""
    temp = directory / "library.html.tmp"
    temp.write_text(html, encoding="utf8")
    temp.replace(directory / "library.html")


def background(directory, root, fast):
    with closing(local.database(directory)) as db:
        return previews.worker(db, directory, root, fast)


def main():
    parser = argparse.ArgumentParser(description="Catalog a video folder without changing the videos.")
    parser.add_argument("folder", nargs="?")
    parser.add_argument("--out", default="MediaIndex", help="Database and report directory")
    parser.add_argument("--tmdb", action="store_true", help="Use TMDB_TOKEN for online matches")
    parser.add_argument("--refresh", action="store_true", help="Refresh TMDB details using saved IDs")
    parser.add_argument("--previews", action="store_true", help="Generate seek previews in a background thread")
    parser.add_argument("--open", action="store_true", help="Open the local report")
    parser.add_argument("--fast-previews", action="store_true", help="Generate approximate keyframe previews")
    parser.add_argument("--no-html", action="store_true", help="Only update JSON and SQLite")
    args = parser.parse_args()
    args.previews = args.previews or args.fast_previews
    if args.open and args.no_html:
        parser.error("--open requires HTML output")
    if not args.folder:
        args.folder = input("Paste the folder containing your movies or shows: ").strip().strip('"')
        args.open = not args.no_html
    root = Path(args.folder).expanduser().resolve()
    directory = Path(args.out).expanduser().resolve()
    if not args.folder or not root.is_dir():
        parser.error("Choose an existing folder")
    for name in ["ffprobe"] + (["ffmpeg"] if args.previews else []):
        if not shutil.which(name):
            parser.error(f"Missing {name}. Install FFmpeg and put its bin directory on PATH.")
    token = os.getenv("TMDB_TOKEN", "").strip()
    if (args.tmdb or args.refresh) and not token:
        parser.error("Set TMDB_TOKEN or omit --tmdb and --refresh to run offline")
    with closing(local.database(directory)) as db:
        errors = local.scan(db, root)
        report(db, directory, errors, not args.no_html)
        output = directory / ("catalog.json" if args.no_html else "library.html")
        print("Local report ready:", output, flush=True)
        if args.open:
            webbrowser.open(output.as_uri())
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(background, directory, root, args.fast_previews) if args.previews else None
            if args.tmdb or args.refresh:
                errors.extend(online.enrich(db, online.client(token), args.refresh, root))
                report(db, directory, errors, not args.no_html)
            if job:
                errors.extend(job.result())
                report(db, directory, errors, not args.no_html)
        for error in errors:
            print("Warning:", error)
        print("Finished. Refresh the report to see updates.")
        return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
