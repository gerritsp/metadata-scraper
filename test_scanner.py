import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import local
import online
import previews
import scanner


class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = local.database(self.root)
        self.addCleanup(self.db.close)

    def test_tag_words(self):
        for raw, title, year in [
            ("Proper.Man.2020", "Proper Man", 2020),
            ("My.DV.Camera.2021.1080p", "My DV Camera", 2021),
            ("The.HDR.Story.WEB-DL", "The HDR Story", None),
            ("2001.A.Space.Odyssey.1968.1080p", "2001 A Space Odyssey", 1968),
            ("Road.2022.NF.WEB-DL", "Road", 2022),
            ("Proper.Man.1080p", "Proper Man", None)
        ]:
            self.assertEqual(local.title_year(raw), (title, year))

    def test_middle(self):
        p = self.root / "sample"
        size = 6 * 65536
        p.write_bytes(bytes(size))
        before = local.fingerprint(p, size)
        with p.open("r+b") as f:
            f.seek(size // 2)
            f.write(b"X")
        self.assertNotEqual(before, local.fingerprint(p, size))

    def test_other_root(self):
        p = self.fake_file()
        p.unlink()
        other = self.root / "separate"
        other.mkdir()
        local.scan(self.db, other)
        self.assertEqual(self.db.execute("SELECT count(*) FROM locations").fetchone()[0], 1)

    def test_incomplete(self):
        self.fake_file()
        self.db.execute("DELETE FROM media_streams")
        scanner.report(self.db, self.root, [], False)
        self.assertFalse((self.root/"library.html").exists())
        self.assertEqual(len(json.loads((self.root/"catalog.json").read_text())), 2)
        scanner.report(self.db, self.root, [])
        self.assertIn("Video details unavailable", (self.root/"library.html").read_text(encoding="utf8"))

    def test_pages(self):
        w = dict(parsed_title="It",year=2017,type="movie")
        hits = [dict(id=1,title="It",release_date="2017-01-01"),
                dict(id=2,title="It",release_date="1990-01-01")]
        def get(path, **kw):
            return dict(total_pages=3, results=hits)
        self.assertEqual(online.match(get, w), 1)
        hits.append(dict(hits[0], id=3))
        self.assertIsNone(online.match(get, w))
        w["year"] = None
        del hits[1:]
        self.assertIsNone(online.match(get, w))

    def test_hdr(self):
        self.fake_file()
        fid = self.db.execute("SELECT id FROM media_files").fetchone()[0]
        for i, label in enumerate(["DOVI configuration record", "HDR Dynamic Metadata SMPTE2094-40 (HDR10+)"]):
            s = dict(index=i+2,codec_type="video", codec_tag_string="hvc1", level=153,
                     pix_fmt="yuv420p10le",profile="Main 10",color_range="tv",
                     side_data_list=[dict(side_data_type=label)])
            local.technical(self.db, fid, dict(streams=[s]))
        fields = "has_dovi,has_hdr10plus,codec_tag_string,level,pix_fmt,profile,color_range"
        rows = list(self.db.execute(f"SELECT {fields} FROM media_streams WHERE stream_index>=2 ORDER BY stream_index"))
        self.assertEqual(tuple(rows[0]), (1,0,"hvc1",153,"yuv420p10le","Main 10","tv"))
        self.assertEqual(tuple(rows[1])[:2], (0,1))

    def test_upgrade(self):
        self.fake_file()
        for col in "codec_tag_string profile level pix_fmt color_range side_data_list has_dovi has_hdr10plus".split():
            self.db.execute(f"ALTER TABLE media_streams DROP COLUMN {col}")
        self.db.commit()
        new = local.database(self.root)
        self.addCleanup(new.close)
        self.assertEqual(new.execute("PRAGMA busy_timeout").fetchone()[0], 30000)
        self.assertEqual(new.execute("SELECT count(*) FROM media_streams WHERE profile IS NULL").fetchone()[0], 2)
        for table in ("media_streams","chapters"):
            self.assertTrue(list(new.execute(f"PRAGMA index_list({table})")))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_fast_repair(self):
        p = self.root / "Example.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=80x60:rate=5",
                        "-t","21","-c:v","mpeg4",str(p)],check=True)
        local.index(self.db, p)
        with patch("previews.os.nice", create=True):
            self.assertFalse(previews.worker(self.db,self.root,self.root,True))
            index = Path(self.db.execute("SELECT trickplay_vtt_path FROM media_files").fetchone()[0])
            self.assertTrue(previews.valid(index,21))
            (index.parent/"sheet-0001.jpg").unlink()
            self.assertFalse(previews.valid(index,21))
            self.assertFalse(previews.worker(self.db,self.root,self.root,True))
            self.assertTrue(previews.valid(index,21))

    def test_names(self):
        for path, expected in [
            ("1917 (2019) 1080p BluRay x265.mkv", ("movie", "1917", 2019, None, [None])),
            ("Blade.Runner.2049.2160p.mp4", ("movie", "Blade Runner 2049", None, None, [None])),
            ("River (2020)/Season 02/S02E05-E07.mkv", ("tv", "River", 2020, 2, [5,6,7])),
            ("River/Season 02/05 - Cold.mp4", ("tv", "River", None, 2, [5])),
            ("River.2x05.WEB-DL.mkv", ("tv", "River", None, 2, [5])),
            ("River.S00E01E03.mkv", ("tv", "River", None, 0, [1,3])),
            ("River.S02E01-1080p.mkv", ("tv", "River", None, 2, [1]))
        ]:
            self.assertEqual(local.parse(Path(path)), expected)

    def fake_file(self, name="River.2020.S02E05-E06.mkv"):
        path = self.root / name
        path.write_bytes(name.encode())
        data = {"format": {"duration": "11.34"}, "streams": [
            dict(index=0, codec_type="video", pix_fmt="yuv420p10le", color_transfer="smpte2084"),
            dict(index=1, codec_type="subtitle", tags={"language":"eng","title":"SDH"},
                 disposition={"forced":1})],
            "chapters":[dict(start_time=0, end_time=10, tags={"title":"Opening"})]}
        with patch("local.probe", return_value=data):
            local.index(self.db, path)
        return path

    def test_tracks(self):
        self.fake_file()
        rows = list(self.db.execute("select * from media_streams order by stream_index"))
        self.assertEqual(rows[0]["bit_depth"], 10)
        self.assertEqual(rows[1]["is_sdh"], 1)
        self.assertEqual(rows[1]["is_forced"], 1)
        self.assertEqual(self.db.execute("select title from chapters").fetchone()[0], "Opening")

    def test_move_and_duplicate(self):
        path = self.fake_file()
        moved = path.rename(self.root / "renamed.mkv")
        shutil.copyfile(moved, path)
        with patch("local.probe", side_effect=AssertionError):
            self.assertFalse(local.scan(self.db, self.root))
            self.assertEqual(len(list(self.db.execute("select * from catalog"))), 4)
            path.unlink()
            self.assertFalse(local.scan(self.db, self.root))
        rows = list(self.db.execute("select * from catalog"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["file_path"], str(moved))
        self.assertFalse(list(self.db.execute("pragma foreign_key_check")))

    def test_episode_order(self):
        for name in ["River.S02E10.Last.mkv", "River.S02E2.First.1080p.mkv",
                     "River.S00E01.Special.mkv", "River.S01E01.1080p.mkv"]:
            self.fake_file(name)
        rows = list(scanner.export_rows(self.db, self.root))
        self.assertEqual([r["episode_order"] for r in rows], ["S00E01","S01E01","S02E02","S02E10"])
        self.assertEqual([r["episode_title"] for r in rows], ["Special",None,"First","Last"])
        self.assertEqual(rows[2]["episode_title_source"], "filename")

    def test_missing_credits(self):
        self.fake_file("River.S02E05.Guess.mkv")
        def get(path, **kw):
            if path.endswith("credits"):
                raise OSError("No credits available")
            return {"search/tv":{"results":[dict(id=42,name="River")]},
                    "tv/42":dict(id=42,name="River"),
                    "tv/42/season/2":{"episodes":[dict(id=44,episode_number=5,name="Blue")]}}[path]
        self.assertEqual(len(online.enrich(self.db, get)), 1)
        row = list(scanner.export_rows(self.db, self.root))[0]
        self.assertEqual(row["episode_title"], "Blue")
        self.assertEqual(row["episode_title_source"], "tmdb")
        self.assertEqual(row["episode_cast"], [])

    def test_tv(self):
        self.fake_file()
        calls = []
        def get(path, **args):
            calls.append(path)
            return {"search/tv":{"results":[dict(id=42,name="River",first_air_date="2020-01-01")]},
                    "tv/42":dict(id=42,name="River",number_of_seasons=3,
                                 credits={"cast":[{"name":"A River","character":"Taylor"}]}),
                    "tv/42/season/2/episode/5/credits":dict(id=44,cast=[{"name":"Sam <Blue>"}],
                        guest_stars=[{"name":"Alex Lee","character":"Doctor"}]),
                    "tv/42/season/2":{"episodes":[dict(id=44,episode_number=5,name="Blue",still_path="/a.jpg")]}}[path]
        self.assertFalse(online.enrich(self.db, get))
        self.assertFalse(online.enrich(self.db, get))
        self.assertEqual(len(calls), 4)
        scanner.report(self.db, self.root, [])
        first, second = json.loads((self.root/"catalog.json").read_text(encoding="utf8"))
        self.assertEqual(first["series_title"], "River")
        self.assertEqual(first["episode_title"], "Blue")
        self.assertEqual(first["cast"][0]["name"], "A River")
        self.assertEqual(first["guest_stars"][0]["character"], "Doctor")
        self.assertEqual(first["episode_cast"][0]["name"], "Sam <Blue>")
        self.assertEqual(second["episode_cast"], [])
        self.assertIsNone(second["episode_title"])
        self.assertIn("Sam &lt;Blue&gt;", (self.root/"library.html").read_text(encoding="utf8"))
        self.assertFalse(online.enrich(self.db, get, True))
        self.assertEqual(calls.count("search/tv"), 1)
        self.assertEqual([tuple(r) for r in self.db.execute(
            "select verified,item_title from catalog order by episode_num")], [(1,"Blue"), (0,None)])

    def test_movie(self):
        self.fake_file("Road (2022).mp4")
        hit = dict(id=8, title="Road", release_date="2022-01-01")
        self.assertFalse(online.enrich(self.db, lambda *a,**kw: {"results":[hit,hit]}))
        self.assertEqual(self.db.execute("select status from works").fetchone()[0], "review")
        def get(path, **args):
            return {"results":[hit]} if path.startswith("search") else dict(hit, runtime=95, imdb_id="tt1")
        self.assertFalse(online.enrich(self.db, get))
        self.assertEqual(self.db.execute("select imdb_id from catalog").fetchone()[0], "tt1")

    def test_timestamps(self):
        self.assertIn("01:00:00.000 --> 01:00:00.123", "".join(previews.vtt(3600.123)))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_real_video(self):
        p = self.root / "Small.2023.mp4"
        subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=64x48:rate=1",
                        "-t","1003","-c:v","mpeg4",str(p)], check=True)
        self.assertFalse(local.scan(self.db, self.root))
        out = self.root / "sheets"
        v = Path(previews.generate(p,1003,out)).read_text()
        self.assertEqual(v.count("-->"),101)
        self.assertIn("sheet-0002.jpg#xywh=0,0,160,90", v)
        self.assertEqual(local.probe(out/"sheet-0002.jpg")["streams"][0]["width"],1600)
        scanner.report(self.db, self.root, [])
        self.assertEqual(json.loads((self.root/"catalog.json").read_text())[0]["duration_sec"],1003)


if __name__ == "__main__":
    unittest.main()
