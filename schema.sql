PRAGMA busy_timeout=30000;
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS works(
 id INTEGER PRIMARY KEY, identity TEXT UNIQUE, type TEXT, parsed_title TEXT, year INTEGER,
 tmdb_id INTEGER, imdb_id TEXT, title TEXT, release_date TEXT, season_count INTEGER,
 poster_path TEXT, backdrop_path TEXT, overview TEXT, genres TEXT, certification TEXT,
 runtime TEXT, credits TEXT, status TEXT DEFAULT 'local');
CREATE TABLE IF NOT EXISTS seasons(
 work_id INTEGER REFERENCES works, season_num INTEGER, tmdb_id INTEGER,
 title TEXT, poster_path TEXT, air_date TEXT, episodes_json TEXT, PRIMARY KEY(work_id,season_num));
CREATE TABLE IF NOT EXISTS media_items(
 id INTEGER PRIMARY KEY, work_id INTEGER REFERENCES works, type TEXT,
 season_num INTEGER, episode_num INTEGER, tmdb_id INTEGER, title TEXT, air_date TEXT,
 still_path TEXT, overview TEXT, runtime INTEGER, verified INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS item_number ON media_items(work_id,ifnull(season_num,-1),ifnull(episode_num,-1));
CREATE TABLE IF NOT EXISTS media_files(
 id INTEGER PRIMARY KEY, file_hash TEXT UNIQUE, container TEXT, format_name TEXT,
 duration_sec REAL, size_bytes INTEGER, bitrate INTEGER, trickplay_vtt_path TEXT);
CREATE TABLE IF NOT EXISTS locations(file_path TEXT PRIMARY KEY,media_file_id INTEGER REFERENCES media_files);
CREATE TABLE IF NOT EXISTS file_items(media_file_id INTEGER REFERENCES media_files,
 media_item_id INTEGER REFERENCES media_items,PRIMARY KEY(media_file_id,media_item_id));
CREATE TABLE IF NOT EXISTS media_streams(
 id INTEGER PRIMARY KEY,media_file_id INTEGER REFERENCES media_files,stream_index INTEGER,
 stream_type TEXT,codec TEXT,width INTEGER,height INTEGER,r_frame_rate TEXT,bit_depth INTEGER,
 color_transfer TEXT,color_primaries TEXT,color_space TEXT,channels INTEGER,channel_layout TEXT,
 language TEXT,is_default INTEGER,is_forced INTEGER,is_sdh INTEGER,title TEXT,
 codec_tag_string TEXT,profile TEXT,level INTEGER,pix_fmt TEXT,color_range TEXT,
 side_data_list TEXT,has_dovi INTEGER,has_hdr10plus INTEGER);
CREATE TABLE IF NOT EXISTS chapters(media_file_id INTEGER REFERENCES media_files,start_sec REAL,end_sec REAL,title TEXT);
CREATE TABLE IF NOT EXISTS episode_credits(
 episode_tmdb_id INTEGER PRIMARY KEY, cast_json TEXT NOT NULL, guests_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS filename_titles(
 file_path TEXT PRIMARY KEY REFERENCES locations(file_path) ON DELETE CASCADE, title TEXT NOT NULL);
BEGIN;
DROP VIEW IF EXISTS catalog;
CREATE VIEW catalog AS
 SELECT w.id work_id,coalesce(w.title,w.parsed_title) title,w.year,w.type,i.season_num,i.episode_num,
 i.title item_title,i.air_date,i.verified,w.status,w.tmdb_id,i.tmdb_id item_tmdb_id,
 w.imdb_id,w.release_date,w.season_count,w.genres,w.certification,w.credits,w.runtime work_runtime,i.runtime episode_runtime, w.poster_path,w.backdrop_path,i.still_path,coalesce(i.overview,w.overview) overview,
 CASE WHEN w.type='tv' THEN coalesce(w.title,w.parsed_title) END series_title,
 CASE WHEN w.type='tv' THEN coalesce(nullif(i.title,''),ft.title) END episode_title,
 CASE WHEN w.type='tv' THEN printf('S%02dE%02d',i.season_num,i.episode_num) END episode_order,
 CASE WHEN w.type='tv' AND nullif(i.title,'') IS NOT NULL THEN 'tmdb'
      WHEN ft.title IS NOT NULL THEN 'filename' END episode_title_source,
 ec.cast_json episode_cast,ec.guests_json guest_stars,
 l.file_path,f.* FROM locations l JOIN media_files f ON f.id=l.media_file_id
 JOIN file_items fi ON fi.media_file_id=f.id JOIN media_items i ON i.id=fi.media_item_id
 JOIN works w ON w.id=i.work_id
 LEFT JOIN filename_titles ft ON ft.file_path=l.file_path
 LEFT JOIN episode_credits ec ON i.type='episode' AND ec.episode_tmdb_id=i.tmdb_id;
COMMIT;
CREATE INDEX IF NOT EXISTS idx_streams_file ON media_streams(media_file_id);
CREATE INDEX IF NOT EXISTS idx_chapters_file ON chapters(media_file_id);
CREATE INDEX IF NOT EXISTS idx_locations_file ON locations(media_file_id);
