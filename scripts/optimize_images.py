#!/usr/bin/env python3
"""Download fixed trip photos, generate compact WebP variants, and localize their URLs."""
import hashlib
import io
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "index.html"
OUT = ROOT / "assets" / "optimized"
SIZES = (360, 480, 960)
HEADERS = {
    "User-Agent": "NuestrosViajesImageOptimizer/1.0 (GitHub Actions)",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}
session = requests.Session()
session.headers.update(HEADERS)

html = INDEX.read_text(encoding="utf-8")
OUT.mkdir(parents=True, exist_ok=True)
converted = {}
failed = []

def convert(source_url):
    if source_url in converted:
        return converted[source_url]
    key = hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:16]
    if all((OUT / f"{key}-{width}.webp").exists() for width in SIZES) and (OUT / f"{key}.webp").exists():
        converted[source_url] = f"assets/optimized/{key}.webp"
        return converted[source_url]
    try:
        response = None
        for attempt in range(5):
            response = session.get(source_url, timeout=35)
            if response.status_code != 429:
                break
            wait = 15 * (attempt + 1)
            print(f"Rate limited by image host; retrying in {wait}s: {source_url}")
            time.sleep(wait)
        response.raise_for_status()
        image = Image.open(io.BytesIO(response.content))
        image = ImageOps.exif_transpose(image)
        image.seek(0)
        has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
        image = image.convert("RGBA" if has_alpha else "RGB")
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        for width in SIZES:
            variant = image.copy()
            if variant.width > width:
                height = max(1, round(variant.height * width / variant.width))
                variant = variant.resize((width, height), Image.Resampling.LANCZOS)
            variant.save(OUT / f"{key}-{width}.webp", "WEBP", quality=80, method=6)
        image.save(OUT / f"{key}.webp", "WEBP", quality=80, method=6)
        converted[source_url] = f"assets/optimized/{key}.webp"
        print(f"OK {source_url} -> {key} ({len(response.content)} bytes)")
    except Exception as exc:
        failed.append((source_url, str(exc)))
        print(f"SKIP {source_url}: {exc}")
        converted[source_url] = source_url
    return converted[source_url]

# Commons images are currently expressed through commonsPhoto(filename).
commons_names = sorted(set(re.findall(r"commonsPhoto\('([^']+)'\)", html)))
commons_map = {}
for filename in commons_names:
    source = "https://commons.wikimedia.org/wiki/Special:FilePath/" + quote(filename, safe="") + "?width=960"
    path = convert(source)
    if path.startswith("assets/"):
        commons_map[filename] = path

# Fixed image URLs embedded in trip data (photo/image properties and the Albacete cover).
direct_urls = set(re.findall(r"(?:photo|image):'((?:https?:)?//[^']+)'", html))
direct_urls.update(re.findall(r"const\s+photo='((?:https?:)?//[^']+)'", html))
for url in sorted(direct_urls):
    local = convert(url)
    if local.startswith("assets/"):
        html = html.replace(url, local)

# Replace the Commons helper with a local lookup and a safe remote fallback for any skipped file.
mapping = "const optimizedCommons=" + json.dumps(commons_map, ensure_ascii=False) + ";"
new = mapping + "\nconst commonsPhoto=file=>optimizedCommons[file]||('https://commons.wikimedia.org/wiki/Special:FilePath/'+encodeURIComponent(file)+'?width=960');"
old = "const commonsPhoto=file=>'https://commons.wikimedia.org/wiki/Special:FilePath/'+encodeURIComponent(file)+'?width=960';"
if old in html:
    html = html.replace(old, new)
else:
    pattern = r"const optimizedCommons=\{[\s\S]*?\};\s*const commonsPhoto=file=>[^\n]*;"
    html, count = re.subn(pattern, lambda _: new, html, count=1)
    if count != 1:
        raise SystemExit("Could not locate existing Commons image map; refusing to rewrite index.html.")

INDEX.write_text(html, encoding="utf-8")
print(f"Converted {sum(1 for value in converted.values() if value.startswith('assets/'))} images; {len(failed)} kept external.")
if failed:
    (ROOT / "assets" / "optimized" / "optimization-skipped.txt").write_text(
        "\n".join(f"{url}\t{reason}" for url, reason in failed), encoding="utf-8"
    )
else:
    skipped_report = ROOT / "assets" / "optimized" / "optimization-skipped.txt"
    if skipped_report.exists():
        skipped_report.unlink()
