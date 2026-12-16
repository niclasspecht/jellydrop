"""Turns finished downloads into a layout that Jellyfin recognises.

Files are hard-linked, so the torrent can keep seeding without using the space twice.
"""
from __future__ import annotations

import datetime
import errno
import os
import re
import shutil

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".flv", ".ogv"}
SUBTITLE_EXT = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx", ".sup"}
KINDS = ("auto", "movie", "show", "other")

# Everything from the first of these tags on is release info, not title.
TAGS = re.compile(
    r"(?<![a-z0-9])(?:2160p|1440p|1080[pi]|720p|576[pi]|540p|480[pi]|4k|uhd|hdr10?|dv|blu-?ray|bd-?rip|br-?rip|web-?dl|"
    r"web-?rip|web|hdtv|pdtv|dvd-?rip|dvd(?:5|9|r)?|remux|[xh][ .]?26[45]|hevc|avc|av1|xvid|divx|aac|ac3|e-?ac3|"
    r"dts|ddp?[ .]?5[ .]1|10bit|proper|repack|multi|complete|german|deutsch|dubbed|dl)(?![a-z0-9])",
    re.I,
)
YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
EPISODE_PATTERNS = (
    re.compile(r"(?<![a-z0-9])s(?P<s>\d{1,2})[ ._-]*e(?P<e>\d{1,3})(?:-?e(?P<e2>\d{1,3}))?(?!\d)", re.I),
    re.compile(r"(?<![a-z0-9])(?P<s>\d{1,2})x(?P<e>\d{2,3})(?!\d)", re.I),
    re.compile(
        r"(?:season|staffel)[ ._-]*(?P<s>\d{1,2})[ ._-]*(?:episode|folge|ep)[ ._-]*(?P<e>\d{1,3})(?!\d)", re.I
    ),
)
# Only used when the season is missing: "Show - 05", "Episode 5", "Folge 5".
LOOSE_EPISODE = re.compile(r"(?:^|[ ._-])(?:(?:episode|folge|ep?)[ ._-]*|- )(?P<e>\d{1,3})(?!\d)", re.I)
SEASON_DIR = re.compile(r"(?:season|staffel|s)[ ._-]*(?P<s>\d{1,2})(?!\d)", re.I)
SAMPLE = re.compile(r"(?<![a-z0-9])(?:sample|trailer)(?![a-z0-9])", re.I)


def safe_name(text: str) -> str:
    text = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    # File names are limited to 255 bytes; leave room for suffixes.
    return text.encode("utf-8")[:150].decode("utf-8", "ignore").strip(" .-_")


def clean_title(text: str) -> tuple[str, str | None]:
    """'Some.Movie.2010.1080p.x264-GRP' -> ('Some Movie', '2010')"""
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", text)  # leading [release group]
    text = re.sub(r"[._]+", " ", text)
    tag = TAGS.search(text)
    if tag and text[: tag.start()].strip(" -([{"):
        text = text[: tag.start()]
    newest = datetime.date.today().year + 1
    years = [m for m in YEAR.finditer(text) if int(m.group(1)) <= newest and text[: m.start()].strip(" -([{")]
    year = None
    if years:
        year = years[-1].group(1)
        text = text[: years[-1].start()]
    text = re.sub(r"\[[^\]]*\]|\(\s*\)", " ", text)
    return safe_name(text.rstrip(" -([{")), year


def find_episode(stem: str):
    for pattern in EPISODE_PATTERNS:
        match = pattern.search(stem)
        if match:
            return match
    return None


def plan(name: str, files: list[tuple[str, int]], kind: str = "auto") -> tuple[str, list[tuple[str, str]]]:
    """Decide where files go.

    name:  torrent name, files: (relative path, size) pairs.
    Returns (kind, [(relative source, library path)]); library paths start with movies/ or shows/.
    """
    videos = [(p, s) for p, s in files if os.path.splitext(p)[1].lower() in VIDEO_EXT]
    real = [(p, s) for p, s in videos if not SAMPLE.search(os.path.basename(p))]
    videos = real or videos
    if kind == "other" or not videos:
        return "other", []
    if kind == "auto":
        kind = "show" if any(find_episode(os.path.basename(p)) for p, _ in videos) else "movie"

    targets = _plan_show(name, videos) if kind == "show" else _plan_movie(name, videos)
    subtitles = [p for p, _ in files if os.path.splitext(p)[1].lower() in SUBTITLE_EXT]
    targets += _plan_subtitles(targets, subtitles)
    return kind, targets


def _plan_show(name, videos):
    targets = []
    root = os.path.splitext(name)[0] if os.path.splitext(name)[1].lower() in VIDEO_EXT else name
    for index, (path, _) in enumerate(sorted(videos), start=1):
        stem, ext = os.path.splitext(os.path.basename(path))
        match = find_episode(stem)
        if match:
            season, episode = int(match.group("s")), int(match.group("e"))
            last = match.groupdict().get("e2")
            prefix = stem[: match.start()]
        else:
            loose = LOOSE_EPISODE.search(stem)
            folder = SEASON_DIR.search(os.path.dirname(path)) or SEASON_DIR.search(root)
            season = int(folder.group("s")) if folder else 1
            episode, last = (int(loose.group("e")), None) if loose else (index, None)
            prefix = stem[: loose.start()] if loose else ""
        title, year = clean_title(prefix)
        if not title:
            # "S01E01.mkv": the show name is only in the torrent or folder name.
            base = root
            cut = find_episode(base) or SEASON_DIR.search(base)
            if cut and base[: cut.start()].strip(" .-_"):
                base = base[: cut.start()]
            title, year = clean_title(base)
        title = title or "Unknown"
        show = f"{title} ({year})" if year else title
        number = f"S{season:02d}E{episode:02d}" + (f"-E{int(last):02d}" if last else "")
        targets.append((path, f"shows/{show}/Season {season:02d}/{title} {number}{ext.lower()}"))
    return targets


def _plan_movie(name, videos):
    targets = []
    largest_path, largest = max(videos, key=lambda v: v[1])
    # Files of similar size are several movies in one torrent; small ones are bonus material.
    mains = [v for v in videos if v[1] * 2 >= largest]
    main_folder = ""
    for path, _ in mains:
        stem, ext = os.path.splitext(os.path.basename(path))
        title, year = clean_title(stem)
        if len(mains) == 1:
            root = os.path.splitext(name)[0] if os.path.splitext(name)[1].lower() in VIDEO_EXT else name
            other_title, other_year = clean_title(root)
            if other_title and (other_year and not year or not title):
                title, year = other_title, other_year
        title = title or "Unknown"
        full = f"{title} ({year})" if year else title
        if path == largest_path:
            main_folder = full
        targets.append((path, f"movies/{full}/{full}{ext.lower()}"))
    for path, size in videos:
        if size * 2 < largest:
            stem, ext = os.path.splitext(os.path.basename(path))
            targets.append((path, f"movies/{main_folder}/extras/{safe_name(stem) or 'Extra'}{ext.lower()}"))
    return targets


def _plan_subtitles(targets, subtitles):
    result = []
    mains = [(s, t) for s, t in targets if "/extras/" not in t]
    for sub in sorted(subtitles):
        stem, ext = os.path.splitext(os.path.basename(sub))
        for source, target in mains:
            video_stem = os.path.splitext(os.path.basename(source))[0]
            if stem.lower().startswith(video_stem.lower()):
                rest = stem[len(video_stem):]
                break
        else:
            if len(mains) != 1:
                continue
            target, rest = mains[0][1], stem
        # Jellyfin reads the language from the dot separated part, e.g. Movie.en.srt
        rest = ".".join(re.findall(r"[^\W_]+", rest))[:60]
        result.append((sub, os.path.splitext(target)[0] + (f".{rest}" if rest else "") + ext.lower()))
    return result


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def place(download_dir: str, media_dir: str, targets: list[tuple[str, str]]) -> list[str]:
    """Link (or copy across file systems) and return the created paths relative to media_dir."""
    base = os.path.realpath(download_dir)
    created = []
    for source, target in targets:
        src = os.path.join(base, source)
        if os.path.islink(src) or not os.path.realpath(src).startswith(base + os.sep):
            raise ValueError(f"unsafe path in torrent: {source!r}")
        stem, ext = os.path.splitext(target)
        dst, copy = os.path.join(media_dir, target), 2
        while os.path.lexists(dst) and not _same_file(src, dst):
            # Jellyfin groups "Movie (2010) - 2.mkv" as another version of the same movie.
            dst = os.path.join(media_dir, f"{stem} - {copy}{ext}")
            copy += 1
        if not os.path.lexists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                os.link(src, dst)
            except OSError as exc:
                if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP):
                    raise
                partial = dst + ".part"
                shutil.copyfile(src, partial)
                os.replace(partial, dst)
        created.append(os.path.relpath(dst, media_dir))
    return created


def remove(media_dir: str, paths: list[str]) -> None:
    """Remove library files created by place() and the folders that become empty."""
    for rel in paths:
        path = os.path.join(media_dir, rel)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        parent = os.path.dirname(path)
        # Stop at movies/ and shows/ themselves.
        while os.path.relpath(parent, media_dir).count(os.sep) >= 1:
            try:
                os.rmdir(parent)
            except OSError:
                break
            parent = os.path.dirname(parent)
