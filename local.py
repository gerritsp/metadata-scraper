"""Local discovery and technical inspection. All paths passed to FFmpeg are absolute."""
from datetime import date
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path

EXTENSIONS = set(".mp4 .mkv .mov .avi .webm .m4v .mpg .mpeg .ts .m2ts .wmv .flv .ogv .vob .mts".split())
EP = re.compile(r"(?i)(?<![a-z0-9])(?:s(\d{1,3})[ ._-]*e|(\d{1,3})x)(\d{1,4})((?:[ ._]*-?[ ._]*e\d{1,4}|-\d{1,3}(?!\d))*)")
SEASON = re.compile(r"(?i)(?:season|s)[ ._-]*(\d{1,3})")
TAG = re.compile(r"(?i)(?<!\w)(?:\d{3,4}[pi]|4k|uhd|web[ .-]?(?:dl|rip)|blu[ .-]?ray|b[dr]rip|remux|hdtv|dvd(?:rip)?|[xh][ .-]?26[45]|hevc|av[1c]|hdr10?|hdr|dolby vision|dv|aac|dts|eac3|ddp|10bit|proper|repack|amzn|nf)(?![a-z])")
YEAR = re.compile(r"(?<!\d)(?:18[89]\d|19\d\d|20\d\d)(?!\d)")


def title_year(raw):
    raw = re.sub(r"[._]+", " ", raw).strip(" -")
    raw = re.sub(r"^\[[^\]]+\]\s*", "", raw)
    # Weak tags inside names need release context before we discard them.
    weak = {"nf", "dv", "av1", "hdr", "proper", "repack", "amzn", "dolby vision"}
    for tag in TAG.finditer(raw):
        prefix = raw[:tag.start()].strip(" -[(")
        if not prefix:
            continue
        rest = raw[tag.end():].strip(" -[]()")
        if tag[0].casefold() in weak:
            dated = any(not prefix[m.end():].strip(" )]") for m in YEAR.finditer(prefix))
            if not dated and not TAG.match(rest):
                continue
        raw = prefix
        break
    year = None
    for match in reversed(list(YEAR.finditer(raw))):
        prefix = raw[:match.start()].strip(" -([")
        if int(match[0]) <= date.today().year + 5 and prefix and not raw[match.end():].strip(" )]-"):
            raw, year = prefix, int(match[0])
            break
    return " ".join(raw.split()), year


def parse(path):
    stem = path.stem
    folder = path.parent
    season_dir = SEASON.fullmatch(folder.name)
    parent = folder.parent if season_dir else folder
    fallback, folder_year = title_year(parent.name)
    m = EP.search(stem)
    if m:
        season = int(m[1] or m[2])
        episodes = [int(m[3])]
        for token in re.finditer(r"(-?)\s*[Ee]?(\d+)", m[4]):
            n = int(token[2])
            if token[1]:
                if not episodes[-1] < n <= episodes[-1] + 500:
                    raise ValueError("Check episode range")
                episodes.extend(range(episodes[-1] + 1, n + 1))
            else:
                episodes.append(n)
        title, year = title_year(stem[:m.start()])
    elif season_dir and (num := re.match(r"(?i)^(?:ep?|episode[ ._-]*)?(\d{1,3})\b", stem.replace("_", " "))):
        season, episodes = int(season_dir[1]), [int(num[1])]
        title, year = fallback, folder_year
    else:
        if season_dir:
            raise ValueError("Missing episode number in season folder")
        title, year = title_year(stem)
        season, episodes = None, [None]
    title = title or fallback
    if not title:
        raise ValueError("No title. Include a title in the filename")
    if title.casefold() == fallback.casefold():
        year = year or folder_year
    return ("tv" if season is not None else "movie", title, year, season, episodes)


def filename_title(path):
    """Use only the text after a single episode marker, before technical tags."""
    stem = path.stem.replace("_", " ")
    marker = EP.search(stem)
    if marker and marker[4]:
        return None
    if not marker and SEASON.fullmatch(path.parent.name):
        marker = re.match(r"(?i)^(?:ep?|episode[ ._-]*)?\d{1,3}\b", stem)
    if not marker:
        return None
    tail = stem[marker.end():].replace(".", " ").strip(" -")
    for tag in TAG.finditer(tail):
        if tag[0].lower() in {"proper", "dv", "nf", "hdr"} and tail[tag.end():].strip():
            continue
        tail = tail[:tag.start()]
        break
    return " ".join(tail.strip(" -[(").split()) or None


def fingerprint(path, size):
    block = 65536
    digest = hashlib.sha256(f"v2:{size}:".encode())
    with path.open("rb") as f:
        if size <= 3 * block:
            digest.update(f.read(size))
        else:
            for offset in (0, (size - block) // 2, size - block):
                f.seek(offset)
                digest.update(f.read(block))
    return digest.hexdigest()


def probe(path):
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
           "-show_streams", "-show_chapters", str(path)]
    result = subprocess.run(cmd, capture_output=True, timeout=120)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace")[:300] or "FFprobe failed")
    data = json.loads(result.stdout)
    if not any(s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
               for s in data.get("streams", [])):
        raise ValueError("No video stream")
    return data


def database(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "library.sqlite3", timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf8"))
    # CREATE TABLE IF NOT EXISTS leaves older installations unchanged.
    existing = {r[1] for r in db.execute("PRAGMA table_info(media_streams)")}
    with db:
        for field in ("codec_tag_string", "profile", "level", "pix_fmt", "color_range",
                      "side_data_list", "has_dovi", "has_hdr10plus"):
            if field not in existing:
                kind = "INTEGER" if field in ("level", "has_dovi", "has_hdr10plus") else "TEXT"
                db.execute(f"ALTER TABLE media_streams ADD COLUMN {field} {kind}")
    return db


def number(x, cast=int):
    try:
        return cast(x)
    except (ValueError, TypeError):
        return None


def technical(db, fid, data):
    for s in data["streams"]:
        kind = s["codec_type"]
        flags = s.get("disposition", {})
        if kind not in ("video", "audio", "subtitle") or flags.get("attached_pic"):
            continue
        tags = {k.lower(): v for k, v in s.get("tags", {}).items()}
        depth = number(s.get("bits_per_raw_sample"))
        if kind == "video" and not depth:
            fmt = s.get("pix_fmt", "")
            m = re.search(r"(?:p|gray|xyz|p0)(9|10|12|14|16)(?:le|be)?$", fmt)
            depth = int(m[1]) if m else (8 if fmt.startswith(("yuv", "nv12", "rgb24")) else None)
        sdh = flags.get("hearing_impaired") or bool(re.search(r"\bsdh\b", tags.get("title", ""), re.I))
        side = s.get("side_data_list") or []
        labels = " ".join(d.get("side_data_type", "") for d in side).casefold()
        dovi = any(label in labels for label in ("dovi", "dolby vision"))
        hdr10plus = any(label in labels for label in ("hdr10+", "hdr10 plus", "2094-40"))
        db.execute("""INSERT INTO media_streams(media_file_id,stream_index,stream_type,codec,
          width,height,r_frame_rate,bit_depth,color_transfer,color_primaries,color_space,
          channels,channel_layout,language,is_default,is_forced,is_sdh,title,
          codec_tag_string,profile,level,pix_fmt,color_range,side_data_list,has_dovi,has_hdr10plus)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (fid, s["index"], kind, s.get("codec_name"), s.get("width"), s.get("height"),
           s.get("r_frame_rate") if kind == "video" else None, depth,
           s.get("color_transfer"), s.get("color_primaries"), s.get("color_space"),
           s.get("channels"), s.get("channel_layout"), tags.get("language"),
           flags.get("default", 0), flags.get("forced", 0), int(sdh), tags.get("title"),
           s.get("codec_tag_string"), s.get("profile"), s.get("level"), s.get("pix_fmt"),
           s.get("color_range"), json.dumps(side), int(dovi), int(hdr10plus)))
    for c in data.get("chapters", []):
        db.execute("INSERT INTO chapters VALUES(?,?,?,?)",
                   (fid, c.get("start_time"), c.get("end_time"), c.get("tags", {}).get("title")))


def index(db, path):
    stat = path.stat()
    key = fingerprint(path, stat.st_size)
    row = db.execute("SELECT id FROM media_files WHERE file_hash=?", (key,)).fetchone()
    if row:
        fid = row[0]
    else:
        kind, title, year, season, episodes = parse(path)
        data = probe(path)
        fmt = data["format"]
    after = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("File changed during scan. Retry after copying")
    with db:
        if not row:
            identity = json.dumps([kind, title.casefold(), year])
            db.execute("INSERT OR IGNORE INTO works(identity,type,parsed_title,year) VALUES(?,?,?,?)",
                       (identity, kind, title, year))
            wid = db.execute("SELECT id FROM works WHERE identity=?", (identity,)).fetchone()[0]
            if season is not None:
                db.execute("INSERT OR IGNORE INTO seasons(work_id,season_num) VALUES(?,?)", (wid, season))
            fid = db.execute("""INSERT INTO media_files(file_hash,container,format_name,duration_sec,
                size_bytes,bitrate) VALUES(?,?,?,?,?,?)""",
                (key, path.suffix[1:].lower(), fmt.get("format_name"), number(fmt.get("duration"), float),
                 stat.st_size, number(fmt.get("bit_rate")))).lastrowid
            technical(db, fid, data)
            for ep in episodes:
                db.execute("""INSERT OR IGNORE INTO media_items(work_id,type,season_num,episode_num)
                    VALUES(?,?,?,?)""", (wid, "movie" if ep is None else "episode", season, ep))
                db.execute("""INSERT OR IGNORE INTO file_items SELECT ?,id FROM media_items
                    WHERE work_id=? AND season_num IS ? AND episode_num IS ?""", (fid, wid, season, ep))
        db.execute("INSERT OR REPLACE INTO locations VALUES(?,?)", (str(path), fid))
        hint = filename_title(path)
        if hint and db.execute("""SELECT count(*)=1 AND min(i.type)='episode'
                FROM file_items fi JOIN media_items i ON i.id=fi.media_item_id
                WHERE fi.media_file_id=?""", (fid,)).fetchone()[0]:
            db.execute("INSERT INTO filename_titles VALUES(?,?)", (str(path), hint))
    return "reused" if row else "new"


def scan(db, root):
    errors = []
    counts = dict(new=0, reused=0)
    for base, dirs, files in os.walk(root, onerror=lambda e: errors.append(str(e))):
        for name in sorted(files):
            p = Path(base) / name
            if p.suffix.lower() not in EXTENSIONS or p.is_symlink():
                continue
            try:
                status = index(db, p)
                counts[status] += 1
                print(status, p, flush=True)
            except (ValueError, OSError, subprocess.SubprocessError, KeyError) as e:
                errors.append(f"{p}: {e}")
    # Keep technical records for offline drives, remove obsolete path mappings only.
    with db:
        for row in db.execute("SELECT file_path FROM locations").fetchall():
            if not Path(row[0]).is_relative_to(root):
                continue
            try:
                Path(row[0]).stat()
            except (FileNotFoundError, NotADirectoryError):
                db.execute("DELETE FROM locations WHERE file_path=?", (row[0],))
            except OSError as e:
                errors.append(str(e))
    print(counts)
    return errors
