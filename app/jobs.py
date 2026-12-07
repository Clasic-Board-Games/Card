"""Background jobs (one at a time, in a worker thread): sync the set list,
import a set's cards, import everything from bulk data, download images."""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import traceback
import unicodedata
import zipfile
from pathlib import Path

from . import db
from .scryfall import client

# "png" = 745x1040 portrait PNG (Scryfall's full-card scan). Others: large (672x936 jpg), normal, small, border_crop.
IMAGE_SIZE = os.environ.get("IMAGE_SIZE", "png")
SKIP_SET_TYPES = {"token", "memorabilia", "minigame", "alchemy", "treasure_chest", "vanguard"}

_q: "queue.Queue[int]" = queue.Queue()


# ---- image paths ---------------------------------------------------------------
def safe_name(text: str, limit: int = 100) -> str:
    text = text.replace(" // ", " - ")
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(".")[:limit] or "unnamed"


def slugify(name: str) -> str:
    """'Ember Drake' -> 'ember-drake'; "Wayfarer's Compass" -> 'wayfarers-compass'; 'Æther Vial' -> 'aether-vial'."""
    name = name.replace("Æ", "Ae").replace("æ", "ae")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"['’`]", "", name.lower())
    return re.sub(r"[^a-z0-9]+", "-", name).strip("-") or "card"


def ext_for(url: str) -> str:
    return ".png" if ".png" in url.split("?")[0] else ".jpg"


def image_urls(card: dict, size: str = IMAGE_SIZE) -> list[str]:
    if "image_uris" in card:
        return [card["image_uris"].get(size) or card["image_uris"].get("normal")]
    return [f["image_uris"].get(size) or f["image_uris"].get("normal")
            for f in card.get("card_faces", []) if "image_uris" in f]


def image_file_name(card: dict, face: int = 0) -> str:
    """File name inside the set folder: the card's name as a slug, e.g. 'ember-drake.png'.
    Back faces get '-back'. If one set has several printings with the same name
    (basic lands, alternate art), the collector number is added: 'forest-277.png'."""
    base = slugify(card.get("name", ""))
    if face:
        base += "-back"
    same = db.one("SELECT COUNT(*) n FROM cards WHERE set_code=? AND name=?", (card["set"], card.get("name", "")))
    if same and same["n"] > 1:
        base += "-" + slugify(card.get("collector_number", ""))
    urls = image_urls(card)
    return base + ext_for(urls[face] if face < len(urls) and urls[face] else IMAGE_SIZE)


def image_path(card: dict, face: int, set_name: str | None = None) -> Path:
    set_name = set_name or card.get("set_name") or card["set"]
    folder = db.IMAGE_DIR / safe_name(f"{card['set'].upper()} - {set_name}")
    return folder / image_file_name(card, face)


def ensure_image(card: dict, face: int = 0) -> Path | None:
    urls = image_urls(card)
    if face >= len(urls) or not urls[face]:
        return None
    dest = image_path(card, face)
    client.download(urls[face], dest)
    return dest


# ---- card styles -------------------------------------------------------------------
STYLES = {"standard": "Standard (full scan)", "noborder": "No border"}
DEFAULT_STYLE = os.environ.get("CARD_STYLE", "standard")


def styled_path(card: dict, face: int, style: str) -> Path:
    src = image_path(card, face)
    if style != "noborder":
        return src
    return src.parent / "noborder" / (src.stem + ".png")


def ensure_styled(card: dict, face: int, style: str) -> Path | None:
    """Return the image in the requested style, making it from the saved scan if needed."""
    src = image_path(card, face)
    if not src.exists() and not ensure_image(card, face):
        return None
    if style != "noborder":
        return src
    dest = styled_path(card, face, style)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        trim_border(src, dest)
    return dest


def trim_border(src: Path, dest: Path) -> None:
    """Remove the solid outer border (black, white, silver or gold) around a card scan.
    Everything inside it stays exactly as printed: name, cost, art, type line, rules
    text, P/T, artist and copyright line. Only the plain border strip is cut off."""
    from PIL import Image, ImageStat

    im = Image.open(src).convert("RGBA")
    w, h = im.size
    rgb = Image.new("RGB", im.size, (0, 0, 0))
    rgb.paste(im, mask=im.getchannel("A"))  # transparent corners read as black, like the border

    def line(box):
        return ImageStat.Stat(rgb.crop(box))

    def border_depth(side: str) -> int:
        size = w if side in ("left", "right") else h
        span = (int(h * 0.08), int(h * 0.92)) if side in ("left", "right") else (int(w * 0.08), int(w * 0.92))
        ref = None
        limit = int(size * 0.08)  # a border is never more than ~8% of the card
        for d in range(limit):
            if side == "left":
                box = (d, span[0], d + 1, span[1])
            elif side == "right":
                box = (w - d - 1, span[0], w - d, span[1])
            elif side == "top":
                box = (span[0], d, span[1], d + 1)
            else:
                box = (span[0], h - d - 1, span[1], h - d)
            st = line(box)
            mean, dev = st.mean, max(st.stddev)
            if ref is None:
                if dev > 18:  # the very edge isn't a plain color: no border here
                    return 0
                ref = mean
                continue
            if dev > 18 or max(abs(a - b) for a, b in zip(mean, ref)) > 28:
                return d
        return limit

    left, right = border_depth("left"), border_depth("right")
    top, bottom = border_depth("top"), border_depth("bottom")
    # The bottom border on most cards holds the artist/copyright line inside the frame;
    # only plain border is removed, and the cut is kept even on both sides.
    side = min(left, right)
    out = im.crop((side, top, w - side, h - bottom))
    out.save(dest, "PNG")


# ---- job queue -------------------------------------------------------------------
def enqueue(kind: str, arg: str = "") -> int:
    existing = db.one("SELECT id FROM jobs WHERE kind=? AND arg=? AND status IN ('queued','running')", (kind, arg))
    if existing:
        return existing["id"]
    jid = db.run("INSERT INTO jobs(kind,arg,status,progress,created_at) VALUES(?,?,'queued','',datetime('now'))",
                 (kind, arg)).lastrowid
    _q.put(jid)
    return jid


def _progress(jid, text):
    db.run("UPDATE jobs SET progress=? WHERE id=?", (text, jid))


def _worker():
    while True:
        jid = _q.get()
        job = db.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if not job:
            continue
        db.run("UPDATE jobs SET status='running' WHERE id=?", (jid,))
        try:
            HANDLERS[job["kind"]](jid, job["arg"])
            db.run("UPDATE jobs SET status='done', finished_at=datetime('now') WHERE id=?", (jid,))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            db.run("UPDATE jobs SET status='failed', error=?, finished_at=datetime('now') WHERE id=?", (str(e)[:500], jid))


def start_worker():
    threading.Thread(target=_worker, daemon=True, name="jobs").start()


# ---- handlers ----------------------------------------------------------------------
def job_sync_sets(jid, _arg):
    sets = client.sets()
    db.upsert_sets(sets)
    db.meta_set("sets_synced_at", db.one("SELECT datetime('now') t")["t"])
    _progress(jid, f"{len(sets)} sets")


def job_import_set(jid, code):
    batch, n = [], 0
    for card in client.set_cards(code):
        batch.append(card)
        n += 1
        if len(batch) >= 175:
            db.upsert_cards(batch)
            batch = []
            _progress(jid, f"{n} cards")
    if batch:
        db.upsert_cards(batch)
    db.run("UPDATE sets SET imported_at=datetime('now') WHERE code=?", (code,))
    _progress(jid, f"{n} cards")


def job_import_all(jid, arg):
    """Download Scryfall's daily bulk file and load every English printing.
    arg: 'paper' (default: skip digital-only and token/memorabilia sets) or 'everything'."""
    info = client.bulk_info("default_cards")
    dest = db.DATA_DIR / "bulk" / "default_cards.json"
    if dest.exists() and db.meta_get("bulk_updated_at") != info.get("updated_at"):
        dest.unlink()
    _progress(jid, f"downloading bulk file ({info.get('size', 0) / 1e6:.0f} MB)")
    client.download(info["download_uri"], dest)
    db.meta_set("bulk_updated_at", info.get("updated_at"))
    if not db.one("SELECT 1 FROM sets LIMIT 1"):
        job_sync_sets(jid, "")
    skip = set()
    if arg != "everything":
        skip = {r["code"] for r in db.q("SELECT code, set_type, digital FROM sets")
                if r["digital"] or r["set_type"] in SKIP_SET_TYPES}
    _progress(jid, "loading cards")
    batch, n = [], 0
    for c in _iter_bulk(dest):
        if c.get("lang", "en") != "en" or c.get("set") in skip:
            continue
        batch.append(c)
        if len(batch) >= 1000:
            db.upsert_cards(batch)
            n += len(batch)
            batch = []
            _progress(jid, f"{n:,} cards loaded")
    if batch:
        db.upsert_cards(batch)
        n += len(batch)
    db.run("UPDATE sets SET imported_at=datetime('now') WHERE code IN (SELECT DISTINCT set_code FROM cards)")
    _progress(jid, f"{n:,} cards loaded")


def _iter_bulk(path: Path):
    """Scryfall's bulk files put one card per line, so stream them instead of
    loading ~500 MB of JSON into memory. Falls back to a full load if needed."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip().rstrip(",")
                if line in ("[", "]", ""):
                    continue
                yield json.loads(line)
    except json.JSONDecodeError:
        with open(path, encoding="utf-8") as f:
            yield from json.load(f)


def job_images(jid, code):
    """Download every image for a set ('*' = every card in the catalog)."""
    rows = db.q("SELECT json FROM cards" + ("" if code == "*" else " WHERE set_code=?"),
                () if code == "*" else (code,))
    new = failed = 0
    for i, r in enumerate(rows, 1):
        card = json.loads(r["json"])
        for face in range(len(image_urls(card))):
            try:
                if not image_path(card, face).exists():
                    ensure_image(card, face)
                    new += 1
            except Exception:  # noqa: BLE001 - keep going, a rerun retries
                failed += 1
        if i % 10 == 0 or i == len(rows):
            _progress(jid, f"{i}/{len(rows)} cards, {new} new images, {failed} failed")


def job_pack(jid, arg):
    """Card pack: card_list.xlsx (one row per card name) + images/<card-name>.png, zipped.
    arg: 'all', 'owned' or 'set:<code>', optionally followed by '|<style>' (e.g. 'owned|noborder')."""
    arg, _, style = arg.partition("|")
    style = style or DEFAULT_STYLE
    from . import export  # local import to avoid a cycle
    where, args = "1=1", ()
    if arg == "owned":
        where = "c.id IN (SELECT card_id FROM collection WHERE qty+foil_qty>0)"
    elif arg.startswith("set:"):
        where, args = "c.set_code=?", (arg[4:],)
    rows = export.card_list_rows(where, args)
    if style != "standard":  # restyled images are always PNG
        for r in rows:
            r["_files"] = [f.rsplit(".", 1)[0] + ".png" for f in r["_files"]]
            r["Image File"] = ", ".join(r["_files"])
    out_dir = db.DATA_DIR / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = db.one("SELECT strftime('%Y%m%d-%H%M','now','localtime') t")["t"]
    label = (arg.replace(":", "-") if arg else "all") + ("" if style == "standard" else f"-{style}")
    tmp = out_dir / f"card-pack-{label}-{stamp}.zip.part"
    failed = []
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:  # images are already compressed
        for i, r in enumerate(rows, 1):
            card = r["_card"]
            for face, fname in enumerate(r["_files"]):
                try:
                    z.write(ensure_styled(card, face, style), f"images/{fname}")
                except Exception:  # noqa: BLE001
                    failed.append(fname)
            if i % 10 == 0 or i == len(rows):
                _progress(jid, f"{i}/{len(rows)} cards packed" + (f", {len(failed)} images failed" if failed else ""))
        z.writestr("card_list.xlsx", export.card_list_workbook(rows))
        if failed:
            z.writestr("MISSING_IMAGES.txt", "These images could not be downloaded; build the pack again to retry:\n" + "\n".join(failed))
    tmp.replace(tmp.with_suffix(""))
    _progress(jid, f"{len(rows)} cards → exports/{tmp.with_suffix('').name}" + (f" ({len(failed)} images missing)" if failed else ""))


HANDLERS = {"sync_sets": job_sync_sets, "import_set": job_import_set,
            "import_all": job_import_all, "images": job_images, "pack": job_pack}
