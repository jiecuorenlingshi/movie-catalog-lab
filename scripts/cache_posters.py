"""Restore the local poster cache from the checked-in Wikimedia image sources."""

from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
from urllib.parse import urlsplit

from prepare_visual_assets import DEST, curl


def cache_poster(entry):
    movie_id, metadata = entry
    target = DEST / f"{movie_id}.jpg"
    if target.is_file():
        return movie_id, True
    url = metadata.get("image_url")
    if not url or urlsplit(url).hostname != "upload.wikimedia.org":
        return movie_id, False
    temporary = target.with_suffix(".part")
    try:
        curl(url.split("?", 1)[0], temporary)
        with temporary.open("rb") as stream:
            header = stream.read(8)
        if not header.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
            return movie_id, False
        temporary.replace(target)
        return movie_id, True
    except (OSError, subprocess.SubprocessError):
        return movie_id, False
    finally:
        temporary.unlink(missing_ok=True)


def main():
    manifest = json.loads((DEST / "posters.json").read_text(encoding="utf-8"))
    records = [(movie_id, entry) for movie_id, entry in manifest.items()
               if movie_id.isascii() and movie_id.isdecimal() and entry.get("image_url")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(cache_poster, records))
    missing = [movie_id for movie_id, cached in results if not cached]
    print(f"Cached {len(results) - len(missing)}/{len(results)} posters.")
    if missing:
        print("Unavailable movie IDs: " + ", ".join(missing))


if __name__ == "__main__":
    main()
