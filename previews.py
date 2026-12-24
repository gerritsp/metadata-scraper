"""One low-priority FFmpeg job at a time."""
import os
import math
import subprocess
import tempfile
from pathlib import Path


def timestamp(ms):
    h, left = divmod(ms, 3600000)
    m, left = divmod(left, 60000)
    return f"{h:02}:{m:02}:{left//1000:02}.{left%1000:03}"


def vtt(duration):
    end = round(duration * 1000)
    yield "WEBVTT\n\n"
    for i, start in enumerate(range(0, end, 10000)):
        sheet, cell = divmod(i, 100)
        yield (f"{timestamp(start)} --> {timestamp(min(start+10000, end))}\n"
               f"sheet-{sheet+1:04}.jpg#xywh={cell%10*160},{cell//10*90},160,90\n\n")


def valid(index, duration):
    if not duration or duration <= 0:
        return False
    try:
        if index.read_text(encoding="utf8") != "".join(vtt(duration)):
            return False
        return all((index.parent / f"sheet-{n+1:04}.jpg").stat().st_size > 0
                   for n in range(math.ceil(round(duration * 1000) / 1000000)))
    except (OSError, UnicodeError):
        return False


def generate(path, duration, target, fast=False):
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target) as staging:
        folder = Path(staging)
        try:
            render(path, duration, folder, fast)
        except ValueError:
            if not fast:
                raise
            for sheet in folder.glob("sheet-*.jpg"):
                sheet.unlink()
            render(path, duration, folder, False)
        for sheet in folder.glob("sheet-*.jpg"):
            sheet.replace(target / sheet.name)
        (folder / "index.vtt").replace(target / "index.vtt")
    return str(target / "index.vtt")


def render(path, duration, target, fast):
    if not duration or duration <= 0:
        raise ValueError("No usable duration")
    count = math.ceil(round(duration * 1000) / 10000)
    sheets = math.ceil(count / 100)
    target.mkdir(parents=True, exist_ok=True)
    filters = ("setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=10,fps=1/10:start_time=0:round=up,scale=160:90:force_original_aspect_ratio=decrease,"
               "pad=160:90:(ow-iw)/2:(oh-ih)/2,setsar=1,"
               f"tpad=stop_mode=clone:stop={count},trim=end_frame={count},tile=10x10")
    cmd = ["ffmpeg","-nostdin","-v","error","-y","-threads","2","-i",str(path),
           "-map","0:V:0","-an","-sn","-filter_threads","1","-vf",filters,
           "-frames:v",str(sheets),"-threads","1","-q:v","3","sheet-%04d.jpg"]
    if fast:
        pos = cmd.index("-i")
        cmd[pos:pos] = ["-skip_frame", "nokey"]
    opts = {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
    run = subprocess.run(cmd, cwd=target, capture_output=True, **opts)
    if run.returncode or not all((target / f"sheet-{i+1:04}.jpg").is_file() for i in range(sheets)):
        raise ValueError(run.stderr.decode(errors="replace")[:300] or "Missing preview sheet")
    output = target / "index.vtt"
    temp = target / "index.tmp"
    temp.write_text("".join(vtt(duration)), encoding="utf8")
    temp.replace(output)
    return str(output)


def worker(db, directory, root, fast=False):
    errors = []
    if hasattr(os, "nice"):
        os.nice(10)
    seen = set()
    for f in db.execute("SELECT DISTINCT id,file_path,file_hash,duration_sec,trickplay_vtt_path FROM catalog").fetchall():
        p = Path(f["file_path"])
        if not p.is_relative_to(root) or f["id"] in seen:
            continue
        seen.add(f["id"])
        target = directory / ("previews-fast" if fast else "previews") / f["file_hash"]
        index = target / "index.vtt"
        if f["trickplay_vtt_path"] == str(index) and valid(index, f["duration_sec"]):
            continue
        try:
            print("Preview", p, flush=True)
            output = generate(p, f["duration_sec"], target, fast)
            with db:
                db.execute("UPDATE media_files SET trickplay_vtt_path=? WHERE id=?", (output, f["id"]))
        except (OSError, ValueError) as e:
            errors.append(f"{p}: {e}")
    return errors
