"""Build small decorative backgrounds once, instead of blurring posters every frame.

Run after adding cached posters. Original poster files and credits are preserved.
Pillow is available through the project's Streamlit dependency.
"""
import json
from pathlib import Path
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'
manifest = WEB / 'assets' / 'posters.json'
entries = json.loads(manifest.read_text(encoding='utf-8'))
destination = WEB / 'assets' / 'ambient'
destination.mkdir(exist_ok=True)
count = 0
for movie_id, entry in entries.items():
    if not entry.get('poster'):
        continue
    source = (WEB / entry['poster'].lstrip('/')).resolve()
    if not source.is_relative_to(WEB.resolve()) or not source.is_file():
        continue
    with Image.open(source) as image:
        rgb = image.convert('RGB')
        sample = rgb.resize((12, 12), Image.Resampling.BILINEAR)
        colors = [sample.getpixel((x, y)) for y in range(12) for x in range(12)]
        colors = [p for p in colors if 40 <= sum(p) / 3 <= 220]
        tone = [round(sum(p[i] for p in colors) / len(colors) * .7) for i in range(3)] if colors else [45, 50, 52]
        small = ImageOps.fit(rgb, (480, 300), Image.Resampling.LANCZOS, centering=(.5, .35))
        small = ImageEnhance.Color(small).enhance(.8).filter(ImageFilter.GaussianBlur(16))
        small.save(destination / f'{movie_id}.jpg', quality=82, optimize=True)
    entry['ambient'] = f'/assets/ambient/{movie_id}.jpg'
    entry['ambient_tone'] = tone
    count += 1
manifest.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(f'{count} ambient backgrounds; {sum(p.stat().st_size for p in destination.glob("*.jpg")):,} bytes')
