# Media Scanner 2

Point this tool at a folder of movies and TV shows. It reads videos in place and builds a searchable report and database. It never moves, edits or deletes videos. No web server or pip packages are needed.

## Upgrading from version 1

Close the scanner and back up the MediaIndex folder first. Replace the program files and keep the same output folder. The scanner adds columns to existing databases automatically. Run once per media root to populate the new fields. The first pass reads each video again because the fingerprint changed. File IDs can change. Old unlinked records and preview directories remain on disk. Use the catalog view for active entries. The next scan reuses the new fingerprints.

For large libraries you can skip the browser report and stream JSON to disk with bounded Python memory per entry. An existing HTML file stays unchanged in this mode.

    py -3 scanner.py "D:\Videos" --no-html

## First run on Windows

1. Extract the entire ZIP into a writable folder such as Documents. Keep the files together.
2. Install Python 3.10 or newer from https://www.python.org/downloads/ and enable Python on PATH if offered.
3. Get a Windows build from https://ffmpeg.org/download.html containing both ffmpeg.exe and ffprobe.exe. Extract it. Search Windows for “Edit environment variables for your account”, select Path, choose Edit and New, then paste the full path to the bin folder containing both programs. Save the changes.
4. In a new PowerShell window check that py -3 --version (or python --version), ffprobe -version and ffmpeg -version work.
5. Double-click **Start-Windows.bat**. Paste a folder path such as D:\Videos and press Enter. Try a small folder first. The report should open in your browser. You can also open **MediaIndex/library.html** yourself.

## Mac or Linux

Install Python 3.10+ and FFmpeg with FFprobe. For example, use brew install python ffmpeg with Homebrew on macOS or sudo apt install python3 ffmpeg on Ubuntu. From the extracted MediaScanner folder run

    python3 scanner.py "$HOME/Movies" --open

## Understanding the report

- River (2020)/Season 02/S02E05-E06.mkv creates two episode entries sharing a single file. River.S02E05.1080p.WEB-DL.mkv, River.2x05.mp4 and Season 02/05 - Cold.mkv inside a show folder also work.
- Example Film (2024) 1080p x265.mp4 becomes Example Film, 2024. Include the series premiere year to distinguish remakes. Without an episode marker or recognizable Season folder, the default is movie. Unusual release tags, numeric titles, anime numbering and extras may need review.
- Search by filename, title, codec or language. Expand **Metadata and tracks** for streams and chapters. Missing values mean the source provided no usable information. Bit depth can be inferred from pixel format. SDH uses subtitle flags or an SDH track title.
- **LOCAL** means no completed online match. **REVIEW** means no unique match was found. With a year, one exact title and year hit on the first page is accepted even for multi-page results. Without a year, multi-page results require review. Alternate season numbering (for example, Hulu versus TMDB for Futurama) is not remapped. **CHECK EPISODE** means the season lookup has not verified that number. A verified number cannot guarantee the file contains that episode.
- Re-run after adding or moving files. There is no continuous watcher. File size and 64 KiB samples from the beginning, middle and end identify previously scanned content. Copies share metadata. Up to 192 KiB is read in full. Larger files can still differ outside the samples. Renames preserve identification. To reparse corrected names, use a fresh output folder with --out CorrectedIndex.
- Scans accumulate in the same output folder. Only missing paths inside the scanned root drop out of the report. Other roots retain their entries even when disconnected. Reconnect and scan again to restore them. Cached metadata stays in SQLite. Symlinks are skipped. A previously indexed path can retain old details if its replacement fails inspection. Read warnings before relying on the report.

## Optional online titles and artwork

Get your own TMDB **API Read Access Token** from https://www.themoviedb.org/settings/api. Review TMDB terms and attribution requirements before distributing an integrated app. This product uses the TMDB API but is not endorsed or certified by TMDB.

Open PowerShell in the extracted folder and run these lines. Close the window afterward. Substitute python for py -3 if needed.

    $env:TMDB_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'TMDB token' -AsSecureString)).Password
    py -3 scanner.py "D:\Videos" --tmdb --open

On macOS or Linux, set TMDB_TOKEN in the environment and run

    python3 scanner.py "$HOME/Movies" --tmdb --open

Only enable this for folders you want to look up. Queries send parsed names, years when available, IDs and season numbers to TMDB. A parsed name may contain private filename text. Videos stay local. Artwork loads when clicked. Keep your token private and avoid sharing the generated index, which includes full file paths.

Matches and season responses are cached. Use --refresh to update by saved IDs, including newly aired episodes. Only locally represented seasons are fetched. Ratings use US certifications when supplied. Credits include up to ten cast and ten crew entries. Reload the report after completion.

## Optional seek previews

    py -3 scanner.py "D:\Videos" --previews --open

You can add --tmdb. One background worker processes videos sequentially at reduced priority where supported. Leave the terminal open until it finishes. It can take a long time and use significant disk space. Finished indexes are reused. Rerun with the same preview option to repair missing or zero-byte sheets or an invalid VTT automatically. The worker starts on request and does not monitor system idle time.

For faster approximate previews, use --fast-previews instead of --previews. This asks FFmpeg to decode keyframes only and retries normal decoding if rendering fails. Results may repeat or drift from cue times on sparse keyframes. Speed depends on the decoder and the video. Each mode has its own output directory.

A compatible player can use each index.vtt and its adjacent JPEGs. Each sheet holds up to 100 letterboxed 160 × 90 frames at 10-second intervals. The last cue ends at the measured duration rounded to milliseconds. The report links to the VTT. The player must implement seek-bar hover display.

## For the developer receiving this project

scanner.py runs the pipeline. local.py parses and probes, online.py handles API calls and previews.py builds thumbnails. Test with synthetic files and simulated TMDB responses by running python -m unittest -v from this folder. Run one scanner at a time per output directory. Exit codes are 0 for completion, 1 for scan warnings and 2 for argument errors.

- MediaIndex/library.sqlite3 is the primary database. See schema.sql. The catalog view returns one row per path and playable item. Works holds movies and series. Seasons caches episode lists. Media_items holds movies and individual episodes. File_items supports multi-episode files and multiple encodes. Locations maps physical paths to media_files. Join media_streams and chapters on media_file_id = catalog.id.
- MediaIndex/catalog.json exports nested streams and chapters. Genres, credits and work_runtime originate as SQLite JSON text. tmdb_id refers to the work and item_tmdb_id to the movie or episode. Year is parsed and release_date is the matched movie release or series premiere date. Artwork fields are relative TMDB paths.
- MediaIndex/library.html is a static snapshot. For very large libraries, query SQLite directly to avoid loading the entire report in memory.

Stream columns include codec_tag_string, profile, level, pix_fmt, color_range and side_data_list (JSON text). The has_dovi and has_hdr10plus flags indicate evidence in FFprobe stream side data. Zero means no matching label was reported. Dynamic metadata visible only at frame level can be missed. Each database connection uses WAL with a 30-second busy timeout. A longer write lock can still cause errors.

Example SQL

    SELECT title, season_num, episode_num, file_path, duration_sec
    FROM catalog ORDER BY title, season_num, episode_num;

## Series titles, episode order and performers

Run a local scan again to update an existing database. To fetch titles and cast, set TMDB_TOKEN as described above and run

    py scanner.py TestMedia --tmdb --open

Refresh the browser when the terminal says Finished. Search by actor, character, show or episode. The scanner makes one extra request per verified local episode for credits and caches successful responses. Use --refresh to update them.

The catalog.json export sorts each series by numeric season and episode, with season 0 specials first. Multi-episode files produce one entry per episode. This follows file numbering and assumes the same order as TMDB. It does not convert alternate streaming or DVD orders.

| JSON field | Meaning |
| --- | --- |
| series_title | Matched show name or locally parsed series title |
| episode_order | Label such as S02E05, with separate numeric season_num and episode_num |
| episode_title | TMDB title or text after a single episode marker in the filename, when available |
| episode_title_source | tmdb, filename or null |
| cast | Up to ten top-billed series or movie performers |
| episode_cast | Performers credited for this episode |
| guest_stars | Guest performers credited for this episode |

Each performer has name, character and tmdb_id fields. Empty arrays mean no credits were available to export. A series role alone is not proof of an appearance in a given episode. For SQLite, series and movie cast are in the credits JSON under cast. Episode cast and guest stars are JSON arrays in the catalog view.

    SELECT series_title, episode_order, episode_title, episode_cast, guest_stars
    FROM catalog WHERE type = 'tv'
    ORDER BY series_title, work_id, season_num, episode_num;
