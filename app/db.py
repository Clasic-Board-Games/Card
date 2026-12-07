"""SQLite storage. Card data from Scryfall lives in `cards`/`sets` and can be
refreshed at any time; what YOU enter lives in `collection`, keyed by the
Scryfall card id, so refreshing or re-importing never touches it."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
IMAGE_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "catalog.db"

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sets (
  code TEXT PRIMARY KEY, name TEXT, set_type TEXT, released_at TEXT, card_count INT,
  digital INT, parent_set_code TEXT, block TEXT, icon_svg_uri TEXT, scryfall_uri TEXT,
  imported_at TEXT, json TEXT);
CREATE TABLE IF NOT EXISTS cards (
  id TEXT PRIMARY KEY, oracle_id TEXT, set_code TEXT, collector_number TEXT, sort_num INT,
  name TEXT, mana_cost TEXT, cmc REAL, type_line TEXT, oracle_text TEXT, rarity TEXT,
  colors TEXT, color_identity TEXT, power TEXT, toughness TEXT, loyalty TEXT, artist TEXT,
  released_at TEXT, lang TEXT, finishes TEXT, price_usd REAL, price_usd_foil REAL, price_eur REAL,
  scryfall_uri TEXT, updated_at TEXT, json TEXT);
CREATE INDEX IF NOT EXISTS cards_set ON cards(set_code, sort_num);
CREATE INDEX IF NOT EXISTS cards_name ON cards(name);
CREATE TABLE IF NOT EXISTS collection (
  card_id TEXT PRIMARY KEY, qty INT DEFAULT 0, foil_qty INT DEFAULT 0, condition TEXT DEFAULT '',
  location TEXT DEFAULT '', notes TEXT DEFAULT '', updated_at TEXT);
CREATE TABLE IF NOT EXISTS card_notes (oracle_id TEXT PRIMARY KEY, rules_notes TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS rulings (card_id TEXT PRIMARY KEY, json TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, arg TEXT, status TEXT, progress TEXT,
  created_at TEXT, finished_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(DB_PATH, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.c = c
    return c


def init():
    conn().executescript(SCHEMA)
    conn().execute("UPDATE jobs SET status='interrupted' WHERE status IN ('queued','running')")
    conn().commit()


def q(sql: str, args=()) -> list[sqlite3.Row]:
    return conn().execute(sql, args).fetchall()


def one(sql: str, args=()):
    return conn().execute(sql, args).fetchone()


def run(sql: str, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    return cur


def meta_get(key, default=None):
    r = one("SELECT value FROM meta WHERE key=?", (key,))
    return r["value"] if r else default


def meta_set(key, value):
    run("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# ---- upserts ---------------------------------------------------------------
def upsert_sets(sets: list[dict]):
    c = conn()
    c.executemany("""INSERT INTO sets(code,name,set_type,released_at,card_count,digital,parent_set_code,
        block,icon_svg_uri,scryfall_uri,json) VALUES(?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(code) DO UPDATE SET name=excluded.name,set_type=excluded.set_type,
        released_at=excluded.released_at,card_count=excluded.card_count,digital=excluded.digital,
        parent_set_code=excluded.parent_set_code,block=excluded.block,icon_svg_uri=excluded.icon_svg_uri,
        scryfall_uri=excluded.scryfall_uri,json=excluded.json""",
        [(s["code"], s["name"], s.get("set_type"), s.get("released_at"), s.get("card_count", 0),
          int(bool(s.get("digital"))), s.get("parent_set_code"), s.get("block"), s.get("icon_svg_uri"),
          s.get("scryfall_uri"), json.dumps(s)) for s in sets])
    c.commit()


def _face(card, field, joiner=" // "):
    if card.get(field) not in (None, ""):
        return card[field]
    return joiner.join(f[field] for f in card.get("card_faces", []) if f.get(field))


def _num(n: str) -> int:
    m = re.match(r"\d+", n or "")
    return int(m.group()) if m else 10**9


def _f(v):
    return float(v) if v not in (None, "") else None


def card_row(c: dict):
    colors = c.get("colors")
    if colors is None:
        colors = sorted({x for f in c.get("card_faces", []) for x in f.get("colors", [])})
    p = c.get("prices") or {}
    return (c["id"], c.get("oracle_id"), c["set"], c.get("collector_number", ""), _num(c.get("collector_number")),
            c.get("name", ""), _face(c, "mana_cost"), c.get("cmc"), _face(c, "type_line"),
            _face(c, "oracle_text", "\n//\n"), c.get("rarity", ""), "".join(colors),
            "".join(c.get("color_identity", [])), _face(c, "power", " / "), _face(c, "toughness", " / "),
            _face(c, "loyalty", " / "), c.get("artist", ""), c.get("released_at", ""), c.get("lang", "en"),
            ",".join(c.get("finishes", [])), _f(p.get("usd")), _f(p.get("usd_foil")), _f(p.get("eur")),
            c.get("scryfall_uri", ""), json.dumps(c))


def upsert_cards(cards: list[dict]):
    c = conn()
    c.executemany("""INSERT INTO cards(id,oracle_id,set_code,collector_number,sort_num,name,mana_cost,cmc,
        type_line,oracle_text,rarity,colors,color_identity,power,toughness,loyalty,artist,released_at,lang,
        finishes,price_usd,price_usd_foil,price_eur,scryfall_uri,json,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))
        ON CONFLICT(id) DO UPDATE SET oracle_id=excluded.oracle_id,set_code=excluded.set_code,
        collector_number=excluded.collector_number,sort_num=excluded.sort_num,name=excluded.name,
        mana_cost=excluded.mana_cost,cmc=excluded.cmc,type_line=excluded.type_line,oracle_text=excluded.oracle_text,
        rarity=excluded.rarity,colors=excluded.colors,color_identity=excluded.color_identity,power=excluded.power,
        toughness=excluded.toughness,loyalty=excluded.loyalty,artist=excluded.artist,released_at=excluded.released_at,
        lang=excluded.lang,finishes=excluded.finishes,price_usd=excluded.price_usd,price_usd_foil=excluded.price_usd_foil,
        price_eur=excluded.price_eur,scryfall_uri=excluded.scryfall_uri,json=excluded.json,updated_at=excluded.updated_at""",
        [card_row(x) for x in cards])
    c.commit()


def save_rules_notes(oracle_id: str, text: str):
    """Your own rules/notes for a card. Stored per card (oracle id), so every printing shares them."""
    run("""INSERT INTO card_notes(oracle_id,rules_notes,updated_at) VALUES(?,?,datetime('now'))
        ON CONFLICT(oracle_id) DO UPDATE SET rules_notes=excluded.rules_notes, updated_at=excluded.updated_at""",
        (oracle_id, text.strip()))


def save_collection(card_id: str, qty: int, foil_qty: int, condition: str, location: str, notes: str):
    run("""INSERT INTO collection(card_id,qty,foil_qty,condition,location,notes,updated_at)
        VALUES(?,?,?,?,?,?,datetime('now')) ON CONFLICT(card_id) DO UPDATE SET qty=excluded.qty,
        foil_qty=excluded.foil_qty,condition=excluded.condition,location=excluded.location,
        notes=excluded.notes,updated_at=excluded.updated_at""",
        (card_id, max(0, qty), max(0, foil_qty), condition, location, notes))
