"""MTG Catalog web app (FastAPI). Run: uvicorn app.main:app --host 0.0.0.0 --port 47390"""
from __future__ import annotations

import csv
import io
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, export, jobs
from .scryfall import ScryfallError, client

HERE = Path(__file__).parent
LAZY_IMAGES = os.environ.get("LAZY_IMAGES", "1") == "1"  # save an image locally the first time it is viewed
PAGE = 60
CONDITIONS = ["", "NM", "LP", "MP", "HP", "DMG"]


@asynccontextmanager
async def lifespan(_app):
    db.init()
    jobs.start_worker()
    if not db.one("SELECT 1 FROM sets LIMIT 1"):
        jobs.enqueue("sync_sets")
    yield


app = FastAPI(title="MTG Catalog", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
tpl = Jinja2Templates(directory=HERE / "templates")
tpl.env.filters["money"] = lambda v: f"${v:,.2f}" if v is not None else "–"
tpl.env.globals["CONDITIONS"] = CONDITIONS
tpl.env.globals["STYLES"] = jobs.STYLES
tpl.env.globals["DEFAULT_STYLE"] = jobs.DEFAULT_STYLE


def render(request: Request, name: str, **ctx):
    return tpl.TemplateResponse(request, name, ctx)


def stats():
    return db.one("""SELECT (SELECT COUNT(*) FROM sets) sets_known,
        (SELECT COUNT(*) FROM sets WHERE imported_at IS NOT NULL) sets_imported,
        (SELECT COUNT(*) FROM cards) cards,
        (SELECT COALESCE(SUM(qty+foil_qty),0) FROM collection) copies,
        (SELECT COUNT(*) FROM collection WHERE qty+foil_qty>0) unique_owned,
        (SELECT COALESCE(SUM(o.qty*COALESCE(c.price_usd,0)+o.foil_qty*COALESCE(c.price_usd_foil,c.price_usd,0)),0)
           FROM collection o JOIN cards c ON c.id=o.card_id) value""")


def get_card(card_id: str, fetch: bool = True) -> dict:
    """A card from the local catalog; if missing, fetch it from Scryfall and add it."""
    r = db.one("SELECT json FROM cards WHERE id=?", (card_id,))
    if r:
        return json.loads(r["json"])
    if not fetch:
        raise HTTPException(404)
    try:
        card = client.card(card_id)
    except ScryfallError as e:
        raise HTTPException(e.status, e.details)
    db.upsert_cards([card])
    return card


# ---- pages -----------------------------------------------------------------------
@app.get("/")
def home(request: Request, type: str = "", q: str = "", imported: str = ""):
    where, args = ["1=1"], []
    if type:
        where.append("s.set_type=?"); args.append(type)
    if q:
        where.append("(s.name LIKE ? OR s.code LIKE ?)"); args += [f"%{q}%", q]
    if imported == "1":
        where.append("s.imported_at IS NOT NULL")
    sets = db.q(f"""SELECT s.*, (SELECT COUNT(*) FROM cards c WHERE c.set_code=s.code) n,
        (SELECT COALESCE(SUM(o.qty+o.foil_qty),0) FROM cards c JOIN collection o ON o.card_id=c.id
         WHERE c.set_code=s.code) owned
        FROM sets s WHERE {' AND '.join(where)} ORDER BY s.released_at DESC, s.code""", args)
    types = [r["set_type"] for r in db.q("SELECT DISTINCT set_type FROM sets ORDER BY set_type")]
    recent = db.q("SELECT * FROM jobs ORDER BY id DESC LIMIT 8")
    return render(request, "home.html", sets=sets, types=types, stats=stats(), jobs=recent,
                  f={"type": type, "q": q, "imported": imported},
                  synced=db.meta_get("sets_synced_at"))


@app.get("/sets/{code}")
def set_page(request: Request, code: str, owned: str = ""):
    s = db.one("SELECT * FROM sets WHERE code=?", (code,))
    if not s:
        raise HTTPException(404, "Unknown set. Sync the set list first.")
    cards = db.q("""SELECT c.id, c.name, c.collector_number, c.rarity, c.price_usd, c.mana_cost,
        COALESCE(o.qty,0) qty, COALESCE(o.foil_qty,0) foil_qty FROM cards c
        LEFT JOIN collection o ON o.card_id=c.id WHERE c.set_code=?""" +
                 (" AND COALESCE(o.qty,0)+COALESCE(o.foil_qty,0)>0" if owned else "") +
                 " ORDER BY c.sort_num, c.collector_number", (code,))
    return render(request, "set.html", s=s, cards=cards, owned=owned,
                  job=db.one("SELECT * FROM jobs WHERE arg=? ORDER BY id DESC LIMIT 1", (code,)))


@app.get("/cards/{card_id}")
def card_page(request: Request, card_id: str):
    card = get_card(card_id)
    own = db.one("SELECT * FROM collection WHERE card_id=?", (card_id,))
    faces = card.get("card_faces") if "image_uris" not in card and card.get("card_faces") else None
    prints = db.q("""SELECT c.id, c.set_code, c.collector_number, s.name set_name, c.price_usd,
        COALESCE(o.qty,0)+COALESCE(o.foil_qty,0) owned FROM cards c LEFT JOIN sets s ON s.code=c.set_code
        LEFT JOIN collection o ON o.card_id=c.id WHERE c.oracle_id=? AND c.id<>? ORDER BY c.released_at DESC""",
                  (card.get("oracle_id"), card_id))
    rn = db.one("SELECT rules_notes FROM card_notes WHERE oracle_id=?", (card.get("oracle_id"),))
    return render(request, "card.html", c=card, own=own, faces=faces, prints=prints,
                  rules_notes=rn["rules_notes"] if rn else "", file_names=[jobs.image_file_name(card, i) for i in range(len(jobs.image_urls(card)))],
                  n_images=len(jobs.image_urls(card)))


@app.get("/cards/{card_id}/rulings")
def card_rulings(card_id: str):
    r = db.one("SELECT json FROM rulings WHERE card_id=? AND fetched_at > datetime('now','-7 days')", (card_id,))
    if r:
        return JSONResponse(json.loads(r["json"]))
    try:
        data = client.rulings(card_id)
    except ScryfallError as e:
        return JSONResponse({"error": e.details}, status_code=502)
    db.run("INSERT OR REPLACE INTO rulings(card_id,json,fetched_at) VALUES(?,?,datetime('now'))", (card_id, json.dumps(data)))
    return JSONResponse(data)


@app.post("/cards/{card_id}/collection")
def card_save(card_id: str, qty: int = Form(0), foil_qty: int = Form(0), condition: str = Form(""),
              location: str = Form(""), notes: str = Form(""), rules_notes: str = Form(""), back: str = Form("")):
    card = get_card(card_id)
    db.save_collection(card_id, qty, foil_qty, condition, location, notes)
    if card.get("oracle_id"):
        db.save_rules_notes(card["oracle_id"], rules_notes)
    return RedirectResponse(back or f"/cards/{card_id}", status_code=303)


@app.post("/api/cards/{card_id}/add")
def card_add(card_id: str, n: int = 1, foil: int = 0):
    """Quick +1 / -1 from the card grids."""
    get_card(card_id)
    o = db.one("SELECT * FROM collection WHERE card_id=?", (card_id,))
    qty, fq = (o["qty"], o["foil_qty"]) if o else (0, 0)
    if foil:
        fq = max(0, fq + n)
    else:
        qty = max(0, qty + n)
    db.save_collection(card_id, qty, fq, o["condition"] if o else "", o["location"] if o else "", o["notes"] if o else "")
    return {"qty": qty, "foil_qty": fq}


@app.get("/search")
def search(request: Request, q: str = "", mode: str = "local", set: str = "", color: str = "", rarity: str = "",
           owned: str = "", page: int = 1):
    results, total, warn, has_more = [], 0, None, False
    if mode == "scryfall" and q:
        try:
            data = client.search(q, page=page)
            total, has_more, warn = data.get("total_cards", 0), data.get("has_more", False), data.get("warnings")
            mine = {r["card_id"]: r["n"] for r in db.q("SELECT card_id, qty+foil_qty n FROM collection")}
            for c in data.get("data", []):
                img = (jobs.image_urls(c, "normal") or [""])[0]
                results.append({"id": c["id"], "name": c["name"], "set_code": c["set"], "set_name": c.get("set_name"),
                                "collector_number": c.get("collector_number"), "rarity": c.get("rarity"),
                                "price_usd": float(c["prices"]["usd"]) if (c.get("prices") or {}).get("usd") else None,
                                "remote_img": img, "owned": mine.get(c["id"], 0)})
        except ScryfallError as e:
            warn = [e.details]
    elif mode == "local" and (q or set or color or rarity or owned):
        where, args = ["1=1"], []
        for term in q.split():
            where.append("(c.name LIKE ? OR c.type_line LIKE ? OR c.oracle_text LIKE ?)")
            args += [f"%{term}%"] * 3
        if set:
            where.append("c.set_code=?"); args.append(set.lower())
        if color == "C":
            where.append("c.colors=''")
        elif color == "M":
            where.append("length(c.colors)>1")
        elif color:
            where.append("c.colors LIKE ?"); args.append(f"%{color}%")
        if rarity:
            where.append("c.rarity=?"); args.append(rarity)
        if owned:
            where.append("COALESCE(o.qty,0)+COALESCE(o.foil_qty,0)>0")
        w = " AND ".join(where)
        total = db.one(f"SELECT COUNT(*) n FROM cards c LEFT JOIN collection o ON o.card_id=c.id WHERE {w}", args)["n"]
        results = db.q(f"""SELECT c.id, c.name, c.set_code, c.collector_number, c.rarity, c.price_usd,
            COALESCE(o.qty,0)+COALESCE(o.foil_qty,0) owned FROM cards c LEFT JOIN collection o ON o.card_id=c.id
            WHERE {w} ORDER BY c.name, c.released_at DESC LIMIT ? OFFSET ?""", args + [PAGE, (page - 1) * PAGE])
        has_more = page * PAGE < total
    return render(request, "search.html", q=q, mode=mode, results=results, total=total, warn=warn,
                  has_more=has_more, page=page, f={"set": set, "color": color, "rarity": rarity, "owned": owned})


@app.get("/collection")
def collection(request: Request):
    rows = db.q("""SELECT c.id, c.name, c.set_code, c.collector_number, c.rarity, c.price_usd, c.price_usd_foil,
        o.qty, o.foil_qty, o.condition, o.location, o.notes FROM collection o JOIN cards c ON c.id=o.card_id
        WHERE o.qty+o.foil_qty>0 ORDER BY c.name""")
    return render(request, "collection.html", rows=rows, stats=stats())


@app.get("/random")
def random_card(q: str = ""):
    try:
        card = client.random(q or None)
    except ScryfallError as e:
        raise HTTPException(e.status, e.details)
    db.upsert_cards([card])
    return RedirectResponse(f"/cards/{card['id']}", status_code=303)


# ---- images ------------------------------------------------------------------------
@app.get("/img/{card_id}/{face}")
def image(card_id: str, face: int = 0, style: str = ""):
    card = get_card(card_id)
    urls = jobs.image_urls(card)
    if face >= len(urls):
        raise HTTPException(404)
    style = style if style in jobs.STYLES else jobs.DEFAULT_STYLE
    if style != "standard":
        try:
            p = jobs.ensure_styled(card, face, style)
            if p:
                return FileResponse(p, headers={"Cache-Control": "max-age=86400"})
        except Exception:  # noqa: BLE001 - fall back to the normal scan
            pass
    path = jobs.image_path(card, face)
    if not path.exists() and LAZY_IMAGES:
        try:
            jobs.ensure_image(card, face)
        except Exception:  # noqa: BLE001 - fall back to Scryfall's CDN
            pass
    if path.exists():
        return FileResponse(path, headers={"Cache-Control": "max-age=86400"})
    return RedirectResponse(urls[face])


# ---- jobs --------------------------------------------------------------------------
@app.post("/jobs/{kind}")
def start_job(kind: str, arg: str = Form(""), back: str = Form("/")):
    if kind not in jobs.HANDLERS:
        raise HTTPException(404)
    jobs.enqueue(kind, arg)
    return RedirectResponse(back, status_code=303)


@app.get("/api/jobs")
def api_jobs():
    return [dict(r) for r in db.q("SELECT * FROM jobs ORDER BY id DESC LIMIT 10")]


@app.get("/api/autocomplete")
def autocomplete(q: str = ""):
    if len(q) < 2:
        return []
    names = [r["name"] for r in db.q("SELECT DISTINCT name FROM cards WHERE name LIKE ? ORDER BY name LIMIT 10", (f"{q}%",))]
    try:
        names += [n for n in client.autocomplete(q) if n not in names]
    except Exception:  # noqa: BLE001 - offline is fine, local names still work
        pass
    return names[:20]


@app.get("/api/named")
def named(name: str):
    """Jump from an autocomplete pick to that card (local first, else Scryfall's fuzzy lookup)."""
    r = db.one("SELECT id FROM cards WHERE name=? ORDER BY released_at DESC LIMIT 1", (name,))
    if r:
        return RedirectResponse(f"/cards/{r['id']}", status_code=303)
    try:
        card = client.named(name)
    except ScryfallError as e:
        raise HTTPException(e.status, e.details)
    db.upsert_cards([card])
    return RedirectResponse(f"/cards/{card['id']}", status_code=303)


# ---- card packs (zip: card_list.xlsx + images named after each card) ---------------
def packs():
    d = db.DATA_DIR / "exports"
    return sorted((p for p in d.glob("card-pack-*.zip")), key=lambda p: p.stat().st_mtime, reverse=True) if d.exists() else []


@app.get("/exports")
def exports_page(request: Request):
    return render(request, "exports.html", packs=[(p.name, p.stat().st_size / 1e6) for p in packs()],
                  sets=db.q("SELECT code, name FROM sets WHERE code IN (SELECT DISTINCT set_code FROM cards) ORDER BY released_at DESC"),
                  jobs=db.q("SELECT * FROM jobs WHERE kind='pack' ORDER BY id DESC LIMIT 5"))


@app.get("/exports/{name}")
def download_pack(name: str):
    match = next((p for p in packs() if p.name == name), None)
    if not match:
        raise HTTPException(404)
    return FileResponse(match, filename=name, media_type="application/zip")


# ---- export / import -------------------------------------------------------------
@app.get("/export.xlsx")
def export_xlsx(owned: str = "", set: str = ""):
    data = export.build(owned_only=bool(owned), set_code=set or None)
    name = "mtg_collection.xlsx" if owned else (f"mtg_{set}.xlsx" if set else "mtg_catalog.xlsx")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


CSV_FIELDS = ["scryfall_id", "set_code", "collector_number", "name", "qty", "foil_qty", "condition", "location", "notes"]


@app.get("/collection.csv")
def collection_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CSV_FIELDS)
    for r in db.q("""SELECT o.*, c.set_code, c.collector_number, c.name FROM collection o
                     JOIN cards c ON c.id=o.card_id WHERE o.qty+o.foil_qty>0 ORDER BY c.name"""):
        w.writerow([r["card_id"], r["set_code"], r["collector_number"], r["name"], r["qty"], r["foil_qty"],
                    r["condition"], r["location"], r["notes"]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="mtg_collection.csv"'})


@app.post("/collection/import")
async def collection_import(request: Request, file: UploadFile):
    """CSV with scryfall_id, or set_code + collector_number, plus qty/foil_qty/condition/location/notes.
    Cards not yet in the catalog are looked up on Scryfall (75 at a time)."""
    text = (await file.read()).decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    done, missing, pending = 0, [], []
    for r in rows:
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        cid = r.get("scryfall_id") or r.get("id")
        if not cid and r.get("set_code") and r.get("collector_number"):
            hit = db.one("SELECT id FROM cards WHERE set_code=? AND collector_number=?",
                         (r["set_code"].lower(), r["collector_number"]))
            cid = hit["id"] if hit else None
        if cid and db.one("SELECT 1 FROM cards WHERE id=?", (cid,)):
            _save_row(cid, r); done += 1
        else:
            pending.append((cid, r))
    for i in range(0, len(pending), 75):
        chunk = pending[i:i + 75]
        ids = [{"id": c} if c else {"set": r["set_code"].lower(), "collector_number": r["collector_number"]}
               if r.get("set_code") else {"name": r.get("name", "")} for c, r in chunk]
        try:
            found = client.collection(ids).get("data", [])
        except Exception:  # noqa: BLE001
            found = []
        db.upsert_cards(found)
        for (cid, r), ident in zip(chunk, ids):
            match = next((c for c in found if c["id"] == cid or
                          (ident.get("set") == c["set"] and ident.get("collector_number") == c["collector_number"]) or
                          (ident.get("name") and ident["name"].lower() == c["name"].lower())), None)
            if match:
                _save_row(match["id"], r); done += 1
            else:
                missing.append(r.get("name") or cid or f"{r.get('set_code')} #{r.get('collector_number')}")
    return render(request, "imported.html", done=done, missing=missing)


def _save_row(cid, r):
    def n(v):
        try:
            return int(float(v or 0))
        except ValueError:
            return 0
    db.save_collection(cid, n(r.get("qty")), n(r.get("foil_qty")), r.get("condition", ""),
                       r.get("location", ""), r.get("notes", ""))
