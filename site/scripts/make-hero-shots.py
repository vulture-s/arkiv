# First-screen pictures: one real search in a running arkiv, photographed and cropped. Nothing is retouched.
# The picture people see under a shared link is made from the same photograph and the page's own headline.
# Usage: python3 site/scripts/make-hero-shots.py http://127.0.0.1:8501 [out dir]
# Needs Pillow, Playwright and Google Chrome, and an arkiv whose library holds the clips below.
# Shoot the version people can download, not the one in the working tree: the picture stands next to its download button.
#
# The clips are 23 cuts from Tears of Steel, (CC) Blender Foundation | mango.blender.org, CC BY 3.0.
# Seconds into the film; the names look like a real card's on purpose:
#   ffmpeg -ss <start> -to <end> -i tears_of_steel.webm -c:v libx264 -crf 19 -pix_fmt yuv420p -c:a aac <name>.mp4
#   A001_C0001 13.5 25.0    A001_C0002 25.0 40.2    A001_C0004 234.6 253.4  A001_C0007 257.9 289.5
#   A001_C0009 295.2 307.7  A001_C0010 338.9 352.7  A001_C0012 356.4 367.6  A001_C0015 409.1 418.7
#   A001_C0018 503.7 521.0  B002_C0001 171.0 183.2  B002_C0002 189.5 206.6  B002_C0005 222.4 234.5
#   B002_C0006 319.9 337.9  B002_C0008 367.7 382.9  B002_C0011 392.5 404.0  B002_C0013 439.0 461.7
#   B002_C0014 552.9 564.2  C003_C0001 79.4 95.3    C003_C0003 98.3 116.6   C003_C0004 116.8 134.8
#   C003_C0006 140.0 158.4  C003_C0008 468.4 485.4  C003_C0009 531.3 552.7
# Published pictures: arkiv v1.10.0, scene descriptions by Qwen3-VL-8B (2026-12-25).
import base64, io, json, re, sys, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parents[1]
BASE = sys.argv[1].rstrip('/')
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else SITE / 'public/img/hero'
VERSION = json.load(urllib.request.urlopen(f'{BASE}/api/version'))['version']
QUERY = {'zh': '兩個人站在橋上', 'en': 'two people on a bridge'}
LOCALE = {'zh': 'zh-TW', 'en': 'en'}
FIRST = 'A001_C0002.mp4'   # the caption under the picture is about this clip: stop if it is not on top
WIDE, PHONE = 680, 660     # viewport widths: the narrowest where the tags stay on one line
ROWS = 5


def search(browser, lang, width):
    """One search, photographed at 2x. Returns the page picture and the rows' bottom edge in CSS pixels."""
    ctx = browser.new_context(viewport={'width': width, 'height': 900}, device_scale_factor=2,
                              locale=LOCALE[lang], color_scheme='dark')
    ctx.add_init_script("localStorage.setItem('arkiv.theme','dark');"
                        f"localStorage.setItem('arkiv.locale','{LOCALE[lang]}')")
    page = ctx.new_page()
    page.goto(f'{BASE}/#/search-live?q={urllib.parse.quote(QUERY[lang])}')
    page.wait_for_selector('.rrow')
    page.wait_for_timeout(3000)   # thumbnails, and the matching lines newer versions fetch afterwards
    first = page.locator('.rrow').first.inner_text()
    if FIRST not in first:
        sys.exit(f'{lang}: {FIRST} is not the first result any more. Change the caption or the search. Got: {first!r}')
    edges = page.evaluate("""(n) => {
      const b = (s, i = 0) => document.querySelectorAll(s)[i].getBoundingClientRect();
      const row = b('.rrow', n - 1), text = document.querySelector('.rrow .snippet').getBoundingClientRect();
      return {top: b('.queryrow').top, bottom: row.bottom, left: row.left, right: row.right, text: text.right};
    }""", ROWS)
    png = page.screenshot()
    ctx.close()
    return Image.open(io.BytesIO(png)).convert('RGB'), edges


def crop(im, left, top, right, bottom):
    return im.crop(tuple(round(v * 2) for v in (left, top, right, bottom)))


def share(browser, lang, headline, shot):
    """The 1200x630 picture for shared links: the headline next to the same search."""
    page = browser.new_page(viewport={'width': 1200, 'height': 630})
    data = base64.b64encode(shot.read_bytes()).decode()
    size = '52px/1.36' if lang == 'zh' else '45px/1.24'
    page.set_content(f"""<meta charset="utf-8">
      <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo+Black&family=Inter:wght@400;700&family=Noto+Sans+TC:wght@400;700&display=block">
      <style>
        body{{margin:0;height:630px;overflow:hidden;position:relative;background:#0a0a0c;color:#f3f2ee;font-family:Inter,'Noto Sans TC',sans-serif}}
        .mark{{position:absolute;left:64px;top:56px;font:34px 'Archivo Black';letter-spacing:-.02em}} .mark b{{color:#18b6dc}}
        h1{{position:absolute;left:64px;top:158px;width:626px;margin:0;font:700 {size} Inter,'Noto Sans TC',sans-serif;letter-spacing:-.01em;word-break:keep-all}}
        small{{position:absolute;left:64px;bottom:44px;font-size:15px;color:#8a8a8e}}
        img{{position:absolute;left:738px;top:104px;width:640px;border:1px solid #26262a}}
      </style>
      <div class="mark">arkiv<b>.</b></div><h1>{headline}</h1>
      <small>Tears of Steel, (CC) Blender Foundation | mango.blender.org</small>
      <img src="data:image/webp;base64,{data}">""")
    page.evaluate('document.fonts.ready')
    png = page.screenshot()
    page.close()
    return Image.open(io.BytesIO(png)).convert('RGB')


def save(im, path, what):
    """The picture, and next to it the note on where it comes from that every picture on the site has."""
    path.parent.mkdir(parents=True, exist_ok=True)
    note = {'prompt': f'ORIGIN: {what}. Real arkiv v{VERSION} web UI (not generated), headless Chrome at 2x, made by '
                      'site/scripts/make-hero-shots.py; no retouching. Footage: Tears of Steel, (CC) Blender Foundation | '
                      'mango.blender.org, CC BY 3.0.',
            'createdAt': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')}
    path.with_name(f'{path.name}.json').write_text(json.dumps(note, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    im.save(path, 'WEBP', quality=86, method=6) if path.suffix == '.webp' else im.save(path, 'JPEG', quality=86, optimize=True)
    print(f'{path.name}: {im.width}x{im.height}, {path.stat().st_size // 1024} KB')


with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome')
    headlines = re.findall(r"^ +h1: '(.+)',$", (SITE / 'src/components/Hero.astro').read_text(encoding='utf-8'), re.M)
    for lang, headline in zip(QUERY, headlines, strict=True):
        im, e = search(browser, lang, WIDE)
        print(lang, e)
        save(crop(im, e['left'] - 24, e['top'] - 8, e['right'] + 24, e['bottom'] + 1), OUT / f'search-{lang}.webp', f'crop of a search for “{QUERY[lang]}”')
        save(share(browser, lang, headline, OUT / f'search-{lang}.webp'), OUT / f'share-{lang}.jpg',
             f'the home page headline next to search-{lang}.webp')
        im, e = search(browser, lang, PHONE)
        print(lang, e)
        save(crop(im, e['left'] - 12, e['top'] - 8, e['text'] + 8, e['bottom'] + 1), OUT / f'search-{lang}-phone.webp',
             f'crop of a search for “{QUERY[lang]}”, for phones')
    browser.close()
