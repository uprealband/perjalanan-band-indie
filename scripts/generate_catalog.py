import json
import re
from pathlib import Path
from html import escape
from mutagen import File

ROOT = Path(__file__).resolve().parents[1]
AUDIO_ROOT = ROOT / "audio"
TRACK_ROOT = ROOT / "track"
OUTPUT = ROOT / "catalog.json"
RAW_BASE = "https://raw.githubusercontent.com/uprealband/perjalanan-band-indie/main/"
ARTWORK_ROOT = ROOT / "artwork"
PREVIOUS_CATALOG = ROOT / "catalog.json"
ARCHIVE_ROOT = ROOT / "archive"


def clean(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return str(value[0]) if value else ""
    return str(value).strip()


def first(tags, *keys):
    for key in keys:
        if key in tags:
            return clean(tags[key])
    return ""


def txxx(tags, name):
    wanted = name.strip().lower()
    for key, value in tags.items():
        if str(key).upper().startswith("TXXX:"):
            desc = clean(getattr(value, "desc", ""))
            if desc.lower() == wanted:
                return clean(getattr(value, "text", value))
    return ""


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")


def year_from(text):
    m = re.search(r"(19|20)\d{2}", text or "")
    return m.group(0) if m else ""


def version_from_filename(path, title):
    stem = path.stem
    stem = re.sub(r"^Uprealband-", "", stem, flags=re.I)
    title_slug = slug(title)
    stem_slug = slug(stem)
    if title_slug and stem_slug.startswith(title_slug + "-"):
        rest = stem_slug[len(title_slug) + 1:]
        return rest.replace("-", " ").title()
    return stem.replace("-", " ").strip()


def release_date(tags):
    raw = first(tags, "TDRC", "TDOR", "TYER", "date", "year")
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return raw[:10]
    if re.match(r"^\d{4}-\d{2}", raw):
        return raw[:7] + "-01"
    y = year_from(raw)
    return f"{y}-01-01" if y else ""


def duration_of(audio):
    if getattr(audio, "info", None) and getattr(audio.info, "length", None):
        seconds = int(round(audio.info.length))
        return f"{seconds // 60}:{seconds % 60:02d}"
    return ""


def cover_for(item_id, audio=None, explicit_cover=""):
    if explicit_cover:
        if re.match(r"^https?://", explicit_cover):
            return explicit_cover
        p = ROOT / explicit_cover.lstrip("/")
        if p.exists():
            return RAW_BASE + p.relative_to(ROOT).as_posix()

    for ext in ("jpg", "jpeg", "webp", "png"):
        p = ARTWORK_ROOT / f"{item_id}.{ext}"
        if p.exists():
            return RAW_BASE + p.relative_to(ROOT).as_posix()

    if audio is not None and getattr(audio, "tags", None):
        # ID3 artwork (MP3).
        for key in audio.tags.keys():
            if str(key).upper().startswith("APIC:"):
                pic = audio.tags[key]
                mime = getattr(pic, "mime", "") or ""
                data = getattr(pic, "data", None)
                if not data:
                    continue
                ext = (
                    "jpg" if mime == "image/jpeg" else
                    "png" if mime == "image/png" else
                    "webp" if mime == "image/webp" else
                    "jpg"
                )
                ARTWORK_ROOT.mkdir(parents=True, exist_ok=True)
                out = ARTWORK_ROOT / f"{item_id}.{ext}"
                out.write_bytes(data)
                return RAW_BASE + out.relative_to(ROOT).as_posix()

        # MP4/M4A artwork is stored in the "covr" atom, not APIC.
        covr = audio.tags.get("covr")
        if covr:
            pictures = covr if isinstance(covr, list) else [covr]
            for pic in pictures:
                data = bytes(pic)
                if not data:
                    continue
                if data.startswith(b"\\x89PNG\\r\\n\\x1a\\n"):
                    ext = "png"
                elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
                    ext = "webp"
                else:
                    ext = "jpg"
                ARTWORK_ROOT.mkdir(parents=True, exist_ok=True)
                out = ARTWORK_ROOT / f"{item_id}.{ext}"
                out.write_bytes(data)
                return RAW_BASE + out.relative_to(ROOT).as_posix()
    return ""


def previous_audio_index():
    """Index the previous catalog so a physical file move does not erase its Karya metadata."""
    index = {}
    if not PREVIOUS_CATALOG.exists():
        return index
    try:
        data = json.loads(PREVIOUS_CATALOG.read_text(encoding="utf-8"))
    except Exception:
        return index

    from urllib.parse import urlparse, unquote

    for key in ("tracks", "podcasts"):
        for item in data.get(key, []):
            audio_url = clean(item.get("audio"))
            if audio_url:
                name = Path(unquote(urlparse(audio_url).path)).name.lower()
                if name:
                    index[f"file:{name}"] = item
            item_id = clean(item.get("id")).lower()
            if item_id:
                index[f"id:{item_id}"] = item
    return index


def audio_candidates():
    """
    Production audio source is archive/YYYY/audio/.
    Legacy audio/ remains a migration fallback only, and archive files win
    when the same basename exists in both locations.
    """
    candidates = []
    archive_names = set()

    if ARCHIVE_ROOT.exists():
        for year_dir in sorted(ARCHIVE_ROOT.iterdir()):
            if not year_dir.is_dir() or not re.fullmatch(r"(?:19|20)\d{2}", year_dir.name):
                continue
            audio_dir = year_dir / "audio"
            if not audio_dir.exists():
                continue
            for path in sorted(audio_dir.rglob("*")):
                if path.is_file() and path.suffix.lower() in (".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".oga"):
                    candidates.append(path)
                    archive_names.add(path.name.lower())

    if AUDIO_ROOT.exists():
        for path in sorted(AUDIO_ROOT.rglob("*")):
            if not path.is_file() or path.suffix.lower() != ".mp3":
                continue
            if path.name.lower() in archive_names:
                continue
            candidates.append(path)

    return candidates


def previous_item_for(path, previous_index):
    from urllib.parse import unquote, urlparse

    name = path.name.lower()
    item = previous_index.get(f"file:{name}")
    if item:
        return item

    try:
        audio, tags, title, artist, album, genre, year = read_common(path)
        version = version_from_filename(path, title)
        key = slug(f"{title}-{version}").lower()
        if key:
            item = previous_index.get(f"id:{key}")
            if item:
                return item
    except Exception:
        pass

    return None


def read_common(path):
    audio = File(path, easy=False)
    if audio is None:
        raise ValueError("invalid or unreadable audio file")
    if audio is None or not getattr(audio, "info", None):
        raise ValueError("audio format is unreadable")
    tags = audio.tags or {}
    title = first(tags, "TIT2", "title") or re.sub(
        r"^Uprealband-", "", path.stem, flags=re.I
    ).replace("-", " ")
    artist = first(tags, "TPE1", "artist") or "Uprealband"
    album = first(tags, "TALB", "album")
    genre = first(tags, "TCON", "genre")
    year = year_from(first(tags, "TDRC", "TYER", "date", "year"))
    return audio, tags, title, artist, album, genre, year


def make_track(path, previous=None):
    rel = path.relative_to(ROOT).as_posix()
    audio, tags, title, artist, album, genre, year = read_common(path)
    version = version_from_filename(path, title)

    # Karya universe is metadata, not folder structure.
    # Explicit UNIVERSE metadata always wins.
    explicit_universe = (
        txxx(tags, "UNIVERSE") or
        txxx(tags, "KARYA_UNIVERSE")
    ).strip().upper()
    previous_universe = clean((previous or {}).get("universe")).strip().upper()
    universe = explicit_universe

    # RE-EVOLUTION is the release universe for AI-assisted variants.
    # "HYBRID" is reserved for versions explicitly marked Hybrid.
    # This prevents an old auto-generated HYBRID value from contaminating
    # a newly tagged AI version.
    if not universe:
        version_probe = version.lower()
        album_probe = album.lower()
        if album_probe == "re-evolution":
            if re.search(r"\\bhybrid\\b", version_probe):
                universe = "HYBRID"
            elif re.search(r"\\bai\\b", version_probe):
                universe = "RE-EVOLUTION"
            elif previous_universe:
                universe = previous_universe
        elif previous_universe:
            universe = previous_universe

    # Deterministic legacy/production mapping for original Evolution releases.
    if not universe:
        album_probe = album.lower()
        version_probe = version.lower()
        if album_probe == "evolution" and re.search(r"original", version_probe):
            universe = "ALBUM"

    # Transitional fallback only for genuinely new files.
    if not universe:
        for candidate in (album, genre, version, title):
            probe = str(candidate).lower()
            if "hybrid" in probe:
                universe = "HYBRID"
                break
            if "soundtrack" in probe:
                universe = "SOUNDTRACK"
                break
            if "cover" in probe:
                universe = "COVER"
                break
            if "album" in probe or "mini album" in probe or "live" in probe:
                universe = "ALBUM"
                break

    track_id = slug(f"{title}-{version}") or slug(path.stem)

    # Preserve editorial format labels from the previous catalog when regenerating
    # the catalog after a new audio upload. Infer GIG MODE for clearly named files
    # as a fallback so a fresh upload cannot silently erase the format label.
    previous_formats = (previous or {}).get("formats", [])
    if isinstance(previous_formats, str):
        previous_formats = [previous_formats] if previous_formats.strip() else []
    formats = [str(value).strip() for value in previous_formats if str(value).strip()]
    if not formats and re.search(r"\bgig\s*mode\b", f"{title} {version}", flags=re.I):
        formats = ["GIG MODE"]

    track = {
        "id": track_id,
        "type": "music",
        "title": title,
        "artist": artist,
        "album": album,
        "year": year,
        "genre": genre,
        "version": version,
        "universe": universe,
        "formats": formats,
        "cover": cover_for(track_id, audio, clean((previous or {}).get("cover"))),
        "audio": RAW_BASE + rel,
        "duration": duration_of(audio),
        "releaseDate": release_date(tags) or clean((previous or {}).get("releaseDate")),
        "featured": bool((previous or {}).get("featured", False)),
    }

    # Editorial links belong to the track metadata. Preserve them whenever
    # the catalog is regenerated after an audio upload.
    for field in ("detailUrl", "lyricsUrl"):
        value = clean((previous or {}).get(field))
        if value:
            track[field] = value

    return track


def make_podcast(path, previous=None):
    rel = path.relative_to(ROOT).as_posix()
    audio, tags, title, artist, album, genre, year = read_common(path)

    comment = ""
    for key, value in tags.items():
        if str(key).upper().startswith("COMM:"):
            comment = clean(getattr(value, "text", value))
            if comment:
                break

    description = (
        txxx(tags, "DESCRIPTION") or
        txxx(tags, "SUMMARY") or
        comment or
        ""
    )
    # This archived MP3 inherited an unrelated title tag from an earlier edit.
    # Use its actual filename so it receives the correct title, ID, and artwork.
    if path.name.lower() == "podcast, masalah pembuatan ai lokal untuk bikin buku digital perjalanan uprealband sejak 2004.mp3":
        title = path.stem

    podcast_id = slug(f"podcast-{title}") or slug(path.stem)

    # No S01 / EP01 generation. Podcast identity comes from its metadata,
    # with the explicit filename correction above for this known bad tag.
    return {
        "id": podcast_id,
        "type": "podcast",
        "title": title,
        "description": description,
        "artist": artist,
        "album": album,
        "year": year,
        "genre": genre,
        "cover": cover_for(podcast_id, audio),
        "audio": RAW_BASE + rel,
        "duration": duration_of(audio),
        "releaseDate": release_date(tags),
    }


FRONT_RE = re.compile(r"^\s*---\s*\n(.*?)\n---\s*\n?", re.S)


def parse_front_matter(text):
    match = FRONT_RE.match(text)
    if not match:
        return {}, text

    data = {}
    for line in match.group(1).splitlines():
        m = re.match(r"^\s*([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.*?)\s*$", line)
        if not m:
            continue
        key, value = m.group(1), m.group(2).strip()
        value = value.strip("\"'")
        data[key] = value
    return data, text[match.end():]


def markdown_to_html(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    paragraph = []

    def flush():
        if paragraph:
            joined = " ".join(x.strip() for x in paragraph).strip()
            if joined:
                # Minimal inline markdown, safely escaped first.
                s = escape(joined)
                s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
                s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
                out.append(f"<p>{s}</p>")
            paragraph.clear()

    for line in lines:
        stripped = line.strip()

        if not stripped:
            flush()
            continue

        m = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if m:
            flush()
            level = len(m.group(1))
            out.append(f"<h{level}>{escape(m.group(2).strip())}</h{level}>")
            continue

        if re.match(r"^[-*]\s+", stripped):
            flush()
            item = re.sub(r"^[-*]\s+", "", stripped)
            if not out or not out[-1].startswith("<ul>"):
                out.append("<ul>")
            out.append(f"<li>{escape(item)}</li>")
            continue

        if stripped.startswith("```"):
            flush()
            # Keep code blocks simple and safe.
            if stripped == "```":
                out.append("<pre><code>")
            else:
                out.append("</code></pre>")
            continue

        paragraph.append(stripped)

    flush()

    # Close a trailing list.
    if out and out[-1].startswith("<li>"):
        out.append("</ul>")

    return "\n".join(out)


def make_story(path):
    raw = path.read_text(encoding="utf-8-sig")
    meta, body = parse_front_matter(raw)

    # Remove a leading title heading from the body if it is used as the title.
    heading = re.search(r"^\s*#\s+(.+?)\s*$", body, re.M)

    title = (
        clean(meta.get("title")) or
        (heading.group(1).strip() if heading else "") or
        re.sub(r"^track-\d+-", "", path.stem, flags=re.I).replace("-", " ").strip()
    )

    chapter_raw = (
        clean(meta.get("chapter")) or
        (re.search(r"track-(\d+)", path.stem, re.I).group(1)
         if re.search(r"track-(\d+)", path.stem, re.I) else "")
    )
    chapter_num = int(chapter_raw) if chapter_raw.isdigit() else None

    date_value = clean(meta.get("date"))
    year_value = year_from(clean(meta.get("year")) or date_value)
    if not year_value:
        year_value = year_from(path.stem)

    excerpt = clean(meta.get("excerpt"))
    if not excerpt:
        plain = re.sub(r"^#+\s+", "", body, flags=re.M)
        plain = re.sub(r"[*_`>]", "", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        excerpt = plain[:220] + ("…" if len(plain) > 220 else "")

    story_id = slug(f"story-{chapter_num or ''}-{title}") or slug(path.stem)

    # Optional TTS audio can be supplied in front matter.
    tts_audio = clean(meta.get("ttsAudio"))
    if tts_audio and not re.match(r"^https?://", tts_audio):
        p = ROOT / tts_audio.lstrip("/")
        if p.exists():
            tts_audio = RAW_BASE + p.relative_to(ROOT).as_posix()

    cover = cover_for(story_id, None, clean(meta.get("cover")))

    # Preserve the full Markdown-derived content for the Blogger Stories renderer.
    content_html = markdown_to_html(body)

    story = {
        "id": story_id,
        "type": "story",
        "title": title,
        "chapter": chapter_num if chapter_num is not None else "",
        "year": year_value,
        "date": date_value,
        "excerpt": excerpt,
        "content": content_html,
        "source": path.relative_to(ROOT).as_posix(),
    }

    if cover:
        story["cover"] = cover
    if tts_audio:
        story["ttsAudio"] = tts_audio
    if clean(meta.get("ttsVoice")):
        story["ttsVoice"] = clean(meta.get("ttsVoice"))
    if clean(meta.get("soundtrackId")):
        story["soundtrackId"] = clean(meta.get("soundtrackId"))
    if clean(meta.get("duration")):
        story["duration"] = clean(meta.get("duration"))

    return story


def load_stories():
    stories = []
    if not TRACK_ROOT.exists():
        print(f"[WARN] Track directory not found: {TRACK_ROOT}")
        return stories

    for path in sorted(TRACK_ROOT.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in (".md", ".markdown", ".txt"):
            continue
        if path.name.lower() in ("readme.md", "readme.markdown", "readme.txt"):
            continue

        try:
            stories.append(make_story(path))
        except Exception as exc:
            print(f"[WARN] Skip story {path}: {exc}")

    stories.sort(
        key=lambda x: (
            x["chapter"] if isinstance(x.get("chapter"), int) else 999999,
            x["title"].lower(),
        )
    )
    return stories



ARCHIVE_PHOTOS_ROOT = ROOT / "archive" / "photos"


def archive_title(folder_name):
    text = re.sub(r"[-_]+", " ", folder_name).strip()
    return re.sub(r"\s+", " ", text).title()


def archive_caption(filename):
    stem = Path(filename).stem
    stem = re.sub(r"[-_]+", " ", stem).strip()
    return re.sub(r"\s+", " ", stem)


def make_archive_photos():
    """Build photo archive entries directly from archive/photos/YYYY/event/."""
    archives = []
    if not ARCHIVE_PHOTOS_ROOT.exists():
        return archives

    from urllib.parse import quote

    for year_dir in sorted(ARCHIVE_PHOTOS_ROOT.iterdir(), reverse=True):
        if not year_dir.is_dir() or not re.fullmatch(r"(?:19|20)\d{2}", year_dir.name):
            continue
        year = year_dir.name
        for event_dir in sorted(year_dir.iterdir(), key=lambda p: p.name.lower()):
            if not event_dir.is_dir():
                continue
            photos = [
                p for p in sorted(event_dir.iterdir(), key=lambda p: p.name.lower())
                if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
            ]
            if not photos:
                continue

            images = []
            captions = []
            for photo in photos:
                rel = photo.relative_to(ROOT).as_posix()
                images.append(RAW_BASE + "/".join(quote(part, safe="") for part in rel.split("/")))
                captions.append(archive_caption(photo.name))

            event_slug = slug(event_dir.name)
            archives.append({
                "id": f"archive-{year}-{event_slug}",
                "type": "photo",
                "year": year,
                "date": year,
                "title": archive_title(event_dir.name),
                "category": "Dokumentasi",
                "images": images,
                "imageCaptions": captions,
            })

    return archives

def main():
    tracks = make_archive_photos()
    podcasts = []
    stories = load_stories()
    previous_index = previous_audio_index()
    audio_errors = []

    for path in audio_candidates():
        try:
            previous = previous_item_for(path, previous_index)
            tags = read_common(path)[1]
            album = clean(read_common(path)[4]).lower()
            genre = clean(read_common(path)[5]).lower()
            explicit_type = txxx(tags, "TYPE").lower()

            # Folder names are NOT semantic types. The legacy track/ directory
            # contains Story source files. Classify by explicit metadata first,
            # then by a small, documented legacy-content rule for known radio/
            # interview recordings whose old files have no podcast tag.
            title_raw = clean(read_common(path)[2])
            version_raw = clean(read_common(path)[3])
            legacy_text = " ".join((path.stem, title_raw, version_raw, clean(read_common(path)[4]), clean(read_common(path)[5]))).lower()

            is_radio_archive = bool(re.search(
                r"wawancara|indie radio|indiemania|madu fm|djwirya|radio asia|pop fm|air ?play|airplay",
                legacy_text,
                flags=re.I,
            ))

            is_podcast = (
                path.name.strip().lower().startswith("podcast")
                or bool(previous and previous.get("type") == "podcast")
                or explicit_type == "podcast"
                or album == "podcast"
                or genre == "podcast"
                or bool(re.search(r"\bpodcast\b", legacy_text, flags=re.I))
                or is_radio_archive
            )

            if is_podcast:
                podcasts.append(make_podcast(path, previous))
            else:
                tracks.append(make_track(path, previous))
        except Exception as exc:
            audio_errors.append(f"{path}: {exc}")
            print(f"[ERROR] Invalid audio: {path}: {exc}")

    if audio_errors:
        print("[ERROR] Catalog generation aborted because one or more archive audio files are invalid.")
        for error in audio_errors:
            print(f" - {error}")
        raise SystemExit(1)

    tracks.sort(
        key=lambda x: (x["releaseDate"] or "0000-00-00", x["title"].lower()),
        reverse=True,
    )
    podcasts.sort(
        key=lambda x: (x["releaseDate"] or "0000-00-00", x["title"].lower())
    )

    if tracks:
        tracks[0]["featured"] = True

    catalog = {
        "tracks": tracks,
        "stories": stories,
        "podcasts": podcasts,
    }

    OUTPUT.write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(
        f"[OK] Wrote {OUTPUT} | "
        f"{len(tracks)} music track(s), "
        f"{len(stories)} story track(s), "
        f"{len(podcasts)} podcast episode(s)"
    )


if __name__ == "__main__":
    main()
