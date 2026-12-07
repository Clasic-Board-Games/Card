#!/usr/bin/env python3
"""
MTG Card Catalog
================
Builds a personal Magic: The Gathering catalog from Scryfall's free public API:

  * an Excel workbook (Summary, Sets and Cards sheets, plus "My Collection"
    columns you can fill in yourself), and
  * card images downloaded into one folder per set.

Data and images come from Scryfall (https://scryfall.com/docs/api). This tool
follows their guidelines: it identifies itself with a User-Agent, waits between
API requests, uses the bulk-data file for "everything" runs, and never
re-downloads an image it already has.

Card data and images are copyright Wizards of the Coast; Scryfall asks that
images are not re-hosted or sold. Personal, non-commercial use only.

Examples
--------
  python mtg_catalog.py --list-sets                    # browse set codes
  python mtg_catalog.py --sets dmu bro                 # two sets, normal images
  python mtg_catalog.py --sets lea --image-size large  # bigger scans
  python mtg_catalog.py --sets mh3 --no-images         # spreadsheet only
  python mtg_catalog.py --all                          # every paper set (huge!)
  python mtg_catalog.py --all --set-types core expansion --since 2015-01-01
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import re
import sys
import time
from pathlib import Path

try:
    import requests
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo
except ImportError:  # pragma: no cover
    sys.exit("Missing packages. Run:  pip install -r requirements.txt")

API = "https://api.scryfall.com"
USER_AGENT = "PersonalMTGCatalog/1.0"
API_DELAY = 0.1      # seconds between API calls (Scryfall asks for 50-100 ms)
IMAGE_DELAY = 0.05   # images are served from a CDN, a small pause is still polite
IMAGE_SIZES = ["small", "normal", "large", "png", "art_crop", "border_crop"]

# Set types that are usually *not* wanted in a personal paper catalog.
DEFAULT_SKIP_TYPES = {"token", "memorabilia", "minigame", "alchemy", "treasure_chest", "vanguard"}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
class Scryfall:
    def __init__(self, cache_dir: Path, refresh: bool = False):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json;q=0.9,*/*;q=0.8"})
        self.cache_dir = cache_dir
        self.refresh = refresh
        self._last = 0.0
        cache_dir.mkdir(parents=True, exist_ok=True)

    def _wait(self, delay: float) -> None:
        gap = time.monotonic() - self._last
        if gap < delay:
            time.sleep(delay - gap)
        self._last = time.monotonic()

    def get_json(self, url: str, params: dict | None = None) -> dict:
        for attempt in range(5):
            self._wait(API_DELAY)
            r = self.s.get(url, params=params, timeout=60)
            if r.status_code == 429:  # rate limited: back off and retry
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 404:
                return {"object": "error", "status": 404, "data": []}
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"Scryfall kept rate-limiting {url}")

    def cached_json(self, name: str, fetch) -> object:
        """Cache API results on disk so a re-run is quick and offline-friendly."""
        path = self.cache_dir / name
        if path.exists() and not self.refresh:
            return json.loads(path.read_text(encoding="utf-8"))
        data = fetch()
        path.write_text(json.dumps(data), encoding="utf-8")
        return data

    def sets(self) -> list[dict]:
        return self.cached_json("sets.json", lambda: self.get_json(f"{API}/sets")["data"])

    def set_cards(self, code: str) -> list[dict]:
        def fetch():
            cards, url = [], f"{API}/cards/search"
            params = {"q": f"e:{code}", "unique": "prints", "order": "set",
                      "include_extras": "true", "include_variations": "true"}
            while url:
                page = self.get_json(url, params)
                cards.extend(page.get("data", []))
                url = page.get("next_page") if page.get("has_more") else None
                params = None  # next_page already carries the query
            return cards
        return self.cached_json(f"cards_{code}.json", fetch)

    def bulk_cards(self) -> list[dict]:
        """All printings in one file (~500 MB). Used for --all instead of thousands of searches."""
        path = self.cache_dir / "default_cards.json"
        if not path.exists() or self.refresh:
            info = self.get_json(f"{API}/bulk-data/default-cards")
            print(f"Downloading bulk card data ({info.get('size', 0) / 1e6:.0f} MB)...")
            with self.s.get(info["download_uri"], stream=True, timeout=600,
                            headers={"Accept-Encoding": "gzip"}) as r:
                r.raise_for_status()
                tmp = path.with_suffix(".part")
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                tmp.replace(path)
        with open(path, "rb") as f:
            head = f.read(2)
        opener = gzip.open if head == b"\x1f\x8b" else open
        with opener(path, "rt", encoding="utf-8") as f:
            return json.load(f)

    def download(self, url: str, dest: Path) -> bool:
        if dest.exists() and dest.stat().st_size > 0:
            return False  # resume: already have it
        dest.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(4):
            self._wait(IMAGE_DELAY)
            r = self.s.get(url, timeout=60, headers={"Accept": "image/*"})
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(r.content)
            tmp.replace(dest)
            return True
        raise RuntimeError(f"Could not download {url}")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def safe_name(text: str, limit: int = 80) -> str:
    text = text.replace(" // ", " - ")
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    text = re.sub(r"\s+", " ", text).strip().rstrip(".")
    return text[:limit] or "unnamed"


def set_folder(s: dict) -> str:
    return safe_name(f"{s['code'].upper()} - {s['name']}")


def card_faces(card: dict, size: str) -> list[tuple[str, str]]:
    """Return [(suffix, url)] - one entry, or two for double-faced cards."""
    if "image_uris" in card:
        return [("", card["image_uris"].get(size, ""))]
    faces = card.get("card_faces") or []
    out = []
    for i, face in enumerate(faces):
        if "image_uris" in face:
            out.append((" (front)" if i == 0 else " (back)", face["image_uris"].get(size, "")))
    return [f for f in out if f[1]]


def face_field(card: dict, field: str, joiner: str = " // ") -> str:
    if card.get(field) not in (None, ""):
        return card[field]
    vals = [f.get(field, "") for f in card.get("card_faces", []) if f.get(field)]
    return joiner.join(vals)


def num_key(card: dict):
    m = re.match(r"(\d+)(.*)", card.get("collector_number", ""))
    return (int(m.group(1)), m.group(2)) if m else (10**9, card.get("collector_number", ""))


# --------------------------------------------------------------------------- #
# Excel
# --------------------------------------------------------------------------- #
HEADER_FILL = PatternFill("solid", fgColor="1F3864")
HEADER_FONT = Font(bold=True, color="FFFFFF")
MINE_FILL = PatternFill("solid", fgColor="FFF2CC")  # "My Collection" columns
LINK_FONT = Font(color="0563C1", underline="single")


def write_sheet(ws, headers, rows, widths, table_name, mine_cols=(), link_cols=()):
    ws.append(headers)
    for r in rows:
        ws.append(r)
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=c)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = widths.get(h, 14)
    ws.freeze_panes = "B2" if len(headers) > 3 else "A2"
    if rows:
        ref = f"A1:{get_column_letter(len(headers))}{len(rows) + 1}"
        t = Table(displayName=table_name, ref=ref)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
        ws.add_table(t)
    idx = {h: i + 1 for i, h in enumerate(headers)}
    for h in mine_cols:
        ws.cell(row=1, column=idx[h]).fill = PatternFill("solid", fgColor="BF8F00")
    for h in link_cols:
        col = idx[h]
        for row in range(2, len(rows) + 2):
            cell = ws.cell(row=row, column=col)
            if cell.value:
                cell.hyperlink = cell.value
                cell.font = LINK_FONT


def build_workbook(path: Path, sets: list[dict], cards_by_set: dict, image_paths: dict,
                   out_dir: Path, embed_thumbs: bool, size: str) -> None:
    wb = Workbook()

    # ---- Summary
    ws = wb.active
    ws.title = "Summary"
    total = sum(len(v) for v in cards_by_set.values())
    have_imgs = sum(1 for v in image_paths.values() if v)
    ws["A1"] = "MTG Personal Card Catalog"
    ws["A1"].font = Font(bold=True, size=18, color="1F3864")
    info = [
        ("Generated", dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Sets", len(sets)),
        ("Cards (printings)", total),
        ("Cards with local image", have_imgs),
        ("Image size", size),
        ("Image folder", str((out_dir / "images").resolve())),
        ("Cards I own (fill in 'Qty Owned' on the Cards sheet)", "=SUM(Cards[Qty Owned])" if total else 0),
        ("My collection value (USD, nonfoil)", "=SUMPRODUCT(Cards[Qty Owned],Cards[Price USD])" if total else 0),
        ("Data source", "Scryfall API (scryfall.com). Card data & images (c) Wizards of the Coast."),
    ]
    for i, (k, v) in enumerate(info, start=3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v).alignment = Alignment(horizontal="left")
    ws.cell(row=10, column=2).number_format = '"$"#,##0.00'
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 60

    # ---- Sets
    ws = wb.create_sheet("Sets")
    headers = ["Set Code", "Set Name", "Set Type", "Release Date", "Card Count",
               "Cards in Catalog", "Digital Only", "Parent Set", "Block",
               "Icon (SVG)", "Scryfall Page", "Image Folder"]
    rows = []
    for s in sets:
        folder = out_dir / "images" / set_folder(s)
        rows.append([
            s["code"].upper(), s["name"], s.get("set_type", ""), s.get("released_at", ""),
            s.get("card_count", 0), len(cards_by_set.get(s["code"], [])),
            "Yes" if s.get("digital") else "No", (s.get("parent_set_code") or "").upper(),
            s.get("block", ""), s.get("icon_svg_uri", ""), s.get("scryfall_uri", ""),
            folder.relative_to(out_dir).as_posix() if folder.exists() else "",
        ])
    write_sheet(ws, headers, rows,
                {"Set Name": 36, "Set Type": 16, "Release Date": 13, "Icon (SVG)": 30,
                 "Scryfall Page": 30, "Image Folder": 40, "Block": 20},
                "Sets", link_cols=("Icon (SVG)", "Scryfall Page", "Image Folder"))

    # ---- Cards
    ws = wb.create_sheet("Cards")
    headers = (["Thumb"] if embed_thumbs else []) + [
        "Set Code", "Set Name", "Collector #", "Card Name", "Mana Cost", "Mana Value",
        "Type Line", "Rarity", "Colors", "Color Identity", "Power", "Toughness", "Loyalty",
        "Oracle Text", "Artist", "Release Date", "Language", "Finishes",
        "Price USD", "Price USD Foil", "Price EUR",
        "Qty Owned", "Qty Foil Owned", "Condition", "Location / Binder", "Notes",
        "Local Image", "Image URL", "Scryfall Page", "Scryfall ID"]
    rows = []
    for s in sets:
        for c in cards_by_set.get(s["code"], []):
            local = image_paths.get(c["id"], "")
            img_url = (card_faces(c, size) or [("", "")])[0][1]
            prices = c.get("prices", {})
            to_f = lambda v: float(v) if v not in (None, "") else None  # noqa: E731
            row = [
                c["set"].upper(), c.get("set_name", s["name"]), c.get("collector_number", ""),
                c.get("name", ""), face_field(c, "mana_cost"), c.get("cmc"),
                face_field(c, "type_line"), c.get("rarity", "").title(),
                "".join(c.get("colors") or [f2 for f in c.get("card_faces", []) for f2 in f.get("colors", [])]) or "C",
                "".join(c.get("color_identity", [])) or "C",
                face_field(c, "power", " / "), face_field(c, "toughness", " / "),
                face_field(c, "loyalty", " / "),
                face_field(c, "oracle_text", "\n//\n"), c.get("artist", ""),
                c.get("released_at", ""), c.get("lang", ""), ", ".join(c.get("finishes", [])),
                to_f(prices.get("usd")), to_f(prices.get("usd_foil")), to_f(prices.get("eur")),
                None, None, "", "", "",
                local, img_url, c.get("scryfall_uri", ""), c["id"],
            ]
            rows.append(([""] if embed_thumbs else []) + row)
    write_sheet(ws, headers, rows,
                {"Thumb": 11, "Set Name": 26, "Card Name": 30, "Type Line": 30, "Oracle Text": 50,
                 "Artist": 20, "Local Image": 45, "Image URL": 30, "Scryfall Page": 30,
                 "Scryfall ID": 38, "Location / Binder": 18, "Notes": 30, "Finishes": 14},
                "Cards",
                mine_cols=("Qty Owned", "Qty Foil Owned", "Condition", "Location / Binder", "Notes"),
                link_cols=("Local Image", "Image URL", "Scryfall Page"))
    idx = {h: i + 1 for i, h in enumerate(headers)}
    for r in range(2, len(rows) + 2):
        for h in ("Price USD", "Price USD Foil"):
            ws.cell(row=r, column=idx[h]).number_format = '"$"#,##0.00'
        ws.cell(row=r, column=idx["Price EUR"]).number_format = '"€"#,##0.00'
        for h in ("Qty Owned", "Qty Foil Owned", "Condition", "Location / Binder", "Notes"):
            ws.cell(row=r, column=idx[h]).fill = MINE_FILL
        ws.cell(row=r, column=idx["Oracle Text"]).alignment = Alignment(wrap_text=False)

    if embed_thumbs and rows:
        _embed_thumbnails(ws, rows, headers, out_dir)

    for sheet in wb.worksheets:  # print nicely: landscape, fit to page width
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    wb.save(path)


def _embed_thumbnails(ws, rows, headers, out_dir: Path) -> None:
    try:
        from openpyxl.drawing.image import Image as XLImage
        from PIL import Image as PILImage
    except ImportError:
        print("  (Pillow not installed - skipping embedded thumbnails)")
        return
    thumb_dir = out_dir / ".thumbs"
    thumb_dir.mkdir(exist_ok=True)
    col = headers.index("Local Image")
    for i, row in enumerate(rows, start=2):
        rel = row[col]
        if not rel:
            continue
        src = out_dir / rel
        if not src.exists():
            continue
        thumb = thumb_dir / (src.stem + "_" + str(i) + ".png")
        if not thumb.exists():
            im = PILImage.open(src)
            im.thumbnail((60, 84))
            im.save(thumb)
        img = XLImage(str(thumb))
        ws.add_image(img, f"A{i}")
        ws.row_dimensions[i].height = 66


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Build a personal MTG catalog (Excel + images) from Scryfall.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--sets", nargs="+", metavar="CODE", help="set codes, e.g. dmu bro lea")
    g.add_argument("--all", action="store_true", help="every set (uses the bulk data file)")
    g.add_argument("--list-sets", action="store_true", help="print all set codes and exit")
    p.add_argument("--out", default="mtg_catalog", help="output folder (default: mtg_catalog)")
    p.add_argument("--image-size", choices=IMAGE_SIZES, default="normal",
                   help="small 146x204, normal 488x680 (default), large 672x936, png 745x1040, art_crop, border_crop")
    p.add_argument("--no-images", action="store_true", help="spreadsheet only, skip image downloads")
    p.add_argument("--embed-thumbs", action="store_true",
                   help="also embed small thumbnails in the Cards sheet (best for a few sets)")
    p.add_argument("--set-types", nargs="+", metavar="TYPE",
                   help="with --all: only these set types (core expansion masters commander draft_innovation ...)")
    p.add_argument("--since", metavar="YYYY-MM-DD", help="with --all: only sets released on/after this date")
    p.add_argument("--include-digital", action="store_true", help="include digital-only (Arena/MTGO) sets")
    p.add_argument("--refresh", action="store_true", help="ignore cached API data and fetch fresh prices/cards")
    p.add_argument("--xlsx", default="mtg_catalog.xlsx", help="workbook file name (inside --out)")
    return p.parse_args(argv)


def choose_sets(all_sets: list[dict], args) -> list[dict]:
    by_code = {s["code"]: s for s in all_sets}
    if args.sets:
        chosen, missing = [], []
        for code in args.sets:
            (chosen.append(by_code[code.lower()]) if code.lower() in by_code else missing.append(code))
        if missing:
            print(f"Unknown set code(s): {', '.join(missing)}  (try --list-sets)")
        return chosen
    out = []
    for s in all_sets:
        if s.get("digital") and not args.include_digital:
            continue
        if args.set_types:
            if s.get("set_type") not in args.set_types:
                continue
        elif s.get("set_type") in DEFAULT_SKIP_TYPES:
            continue
        if args.since and (s.get("released_at") or "") < args.since:
            continue
        if s.get("card_count", 0) == 0:
            continue
        out.append(s)
    return out


def main(argv=None, client: Scryfall | None = None) -> int:
    args = parse_args(argv)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    sf = client or Scryfall(out_dir / ".cache", refresh=args.refresh)

    all_sets = sf.sets()
    if args.list_sets:
        for s in sorted(all_sets, key=lambda s: s.get("released_at") or ""):
            flag = " (digital)" if s.get("digital") else ""
            print(f"{s['code']:<7} {s.get('released_at', ''):<11} {s.get('set_type', ''):<17} "
                  f"{s.get('card_count', 0):>5}  {s['name']}{flag}")
        return 0

    sets = choose_sets(all_sets, args)
    if not sets:
        print("No sets selected.")
        return 1
    sets.sort(key=lambda s: (s.get("released_at") or "", s["code"]))
    print(f"Selected {len(sets)} set(s), about {sum(s.get('card_count', 0) for s in sets):,} cards.")

    # ---- card data
    cards_by_set: dict[str, list[dict]] = {}
    if args.all:
        wanted = {s["code"] for s in sets}
        for c in sf.bulk_cards():
            if c.get("set") in wanted and c.get("lang", "en") == "en":
                cards_by_set.setdefault(c["set"], []).append(c)
    else:
        for i, s in enumerate(sets, 1):
            print(f"[{i}/{len(sets)}] Fetching card list for {s['code'].upper()} - {s['name']}")
            cards_by_set[s["code"]] = sf.set_cards(s["code"])
    for v in cards_by_set.values():
        v.sort(key=num_key)

    # ---- images
    image_paths: dict[str, str] = {}
    if not args.no_images:
        total = sum(len(v) for v in cards_by_set.values())
        done = new = failed = 0
        for s in sets:
            folder = out_dir / "images" / set_folder(s)
            for c in cards_by_set.get(s["code"], []):
                done += 1
                faces = card_faces(c, args.image_size)
                ext = ".png" if args.image_size == "png" else ".jpg"
                first = ""
                for suffix, url in faces:
                    dest = folder / safe_name(f"{c.get('collector_number', '')} - {c.get('name', '')}{suffix}", 120)
                    dest = dest.with_name(dest.name + ext)
                    try:
                        new += sf.download(url, dest)
                        first = first or dest.relative_to(out_dir).as_posix()
                    except Exception as e:  # keep going; a re-run will retry it
                        failed += 1
                        print(f"  ! {c.get('name')} ({s['code']}): {e}")
                image_paths[c["id"]] = first
                if done % 25 == 0 or done == total:
                    print(f"  images {done}/{total}  (new {new}, failed {failed})", end="\r")
        print()

    # ---- workbook
    xlsx = out_dir / args.xlsx
    print(f"Writing {xlsx} ...")
    build_workbook(xlsx, sets, cards_by_set, image_paths, out_dir, args.embed_thumbs, args.image_size)
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
