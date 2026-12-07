"""Excel export of the catalog, including your collection columns."""
from __future__ import annotations

import datetime as dt
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

import json

from . import db, jobs

COLOR_NAMES = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}
CARD_LIST_HEADERS = ["Card Name", "Mana Cost", "Mana Value", "Type Line", "Rarity", "Colors", "Power",
                     "Toughness", "Loyalty", "Oracle Text", "Image File", "Rules / Notes", "Set", "Collector #",
                     "Qty Owned"]
CARD_LIST_WIDTHS = {"Card Name": 30, "Mana Cost": 14, "Mana Value": 11, "Type Line": 30, "Rarity": 11,
                    "Colors": 14, "Power": 8, "Toughness": 10, "Loyalty": 8, "Oracle Text": 60,
                    "Image File": 32, "Rules / Notes": 40, "Set": 8, "Collector #": 11}


def color_name(colors: str) -> str:
    if not colors:
        return "Colorless"
    return "/".join(COLOR_NAMES.get(c, c) for c in colors)


def pt_text(c) -> str:
    if c["power"] or c["toughness"]:
        return f"{c['power']}/{c['toughness']}"
    return f"Loyalty {c['loyalty']}" if c["loyalty"] else ""


def card_list_rows(where: str = "1=1", args=()) -> list[dict]:
    """One row per card NAME. When a card has several printings, the one you own is
    used (most copies first), otherwise the newest printing. Image files are named
    from the card name ('ember-drake.png'); if two different cards would get the
    same file name, the second gets '-2'."""
    rows = db.q(f"""SELECT c.*, COALESCE(o.qty,0)+COALESCE(o.foil_qty,0) owned, n.rules_notes
        FROM cards c LEFT JOIN collection o ON o.card_id=c.id LEFT JOIN card_notes n ON n.oracle_id=c.oracle_id
        WHERE {where} ORDER BY owned DESC, c.released_at DESC, c.set_code, c.sort_num""", args)
    picked, used, total_owned = {}, set(), {}
    for r in rows:
        total_owned[r["name"]] = total_owned.get(r["name"], 0) + r["owned"]
        if r["name"] not in picked:
            picked[r["name"]] = r
    out = []
    for name in sorted(picked):
        r = picked[name]
        card = json.loads(r["json"])
        slug, k = jobs.slugify(name), 2
        while slug in used:
            slug, k = f"{jobs.slugify(name)}-{k}", k + 1
        used.add(slug)
        urls = jobs.image_urls(card)
        files = [slug + ("-back" if i else "") + jobs.ext_for(u or jobs.IMAGE_SIZE) for i, u in enumerate(urls)]
        out.append({"Card Name": name, "Mana Cost": r["mana_cost"] or "", "Mana Value": r["cmc"],
                    "Type Line": r["type_line"] or "", "Rarity": (r["rarity"] or "").title(),
                    "Colors": color_name(r["colors"]), "Power": r["power"] or "", "Toughness": r["toughness"] or "",
                    "Loyalty": r["loyalty"] or "", "Oracle Text": r["oracle_text"] or "",
                    "Image File": ", ".join(files), "Rules / Notes": r["rules_notes"] or "",
                    "Set": r["set_code"].upper(), "Collector #": r["collector_number"],
                    "Qty Owned": total_owned[name], "_card": card, "_files": files})
    return out


def _card_list_sheet(ws, rows):
    _sheet(ws, CARD_LIST_HEADERS, [[r[h] for h in CARD_LIST_HEADERS] for r in rows], CARD_LIST_WIDTHS,
           "CardList", mine=("Rules / Notes",))
    col = CARD_LIST_HEADERS.index("Oracle Text") + 1
    for row in ws.iter_rows(min_row=2, min_col=col, max_col=col):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")


def card_list_workbook(rows) -> bytes:
    wb = Workbook()
    _card_list_sheet(wb.active, rows)
    wb.active.title = "Card List"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

HEAD = PatternFill("solid", fgColor="1F3864")
MINE_HEAD = PatternFill("solid", fgColor="BF8F00")
MINE = PatternFill("solid", fgColor="FFF2CC")


def _sheet(ws, headers, rows, widths, name, mine=(), money=(), links=()):
    ws.append(headers)
    for r in rows:
        ws.append(list(r))
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=i)
        c.fill = MINE_HEAD if h in mine else HEAD
        c.font = Font(bold=True, color="FFFFFF")
        ws.column_dimensions[get_column_letter(i)].width = widths.get(h, 13)
    ws.freeze_panes = "A2"
    if rows:
        t = Table(displayName=name, ref=f"A1:{get_column_letter(len(headers))}{len(rows) + 1}")
        t.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True)
        ws.add_table(t)
    idx = {h: i + 1 for i, h in enumerate(headers)}
    for r in range(2, len(rows) + 2):
        for h in money:
            ws.cell(row=r, column=idx[h]).number_format = '"$"#,##0.00'
        for h in mine:
            ws.cell(row=r, column=idx[h]).fill = MINE
        for h in links:
            c = ws.cell(row=r, column=idx[h])
            if c.value:
                c.hyperlink = c.value
                c.font = Font(color="0563C1", underline="single")
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _img_rel(c) -> str:
    """Where this printing's image is stored, relative to the data folder."""
    card = json.loads(c["json"])
    if not jobs.image_urls(card):
        return ""
    return jobs.image_path(card, 0).relative_to(db.DATA_DIR).as_posix()


def build(owned_only: bool = False, set_code: str | None = None) -> bytes:
    where, args = [], []
    if owned_only:
        where.append("(COALESCE(o.qty,0)+COALESCE(o.foil_qty,0))>0")
    if set_code:
        where.append("c.set_code=?")
        args.append(set_code)
    wsql = ("WHERE " + " AND ".join(where)) if where else ""
    cards = db.q(f"""SELECT c.*, s.name set_name, o.qty, o.foil_qty, o.condition, o.location, o.notes,
        n.rules_notes FROM cards c LEFT JOIN sets s ON s.code=c.set_code LEFT JOIN collection o ON o.card_id=c.id
        LEFT JOIN card_notes n ON n.oracle_id=c.oracle_id
        {wsql} ORDER BY s.released_at, c.set_code, c.sort_num, c.collector_number""", args)
    sets = db.q("""SELECT s.*, COUNT(c.id) n, SUM(COALESCE(o.qty,0)+COALESCE(o.foil_qty,0)) owned
        FROM sets s JOIN cards c ON c.set_code=s.code LEFT JOIN collection o ON o.card_id=c.id
        GROUP BY s.code ORDER BY s.released_at""")

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "MTG Personal Card Catalog"
    ws["A1"].font = Font(bold=True, size=18, color="1F3864")
    rows = [("Exported", dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
            ("Filter", ("owned cards only" if owned_only else "all cards") + (f", set {set_code.upper()}" if set_code else "")),
            ("Sets", len(sets)), ("Cards (printings)", len(cards)),
            ("Copies owned", "=SUM(Cards[Qty Owned])+SUM(Cards[Foil Owned])" if cards else 0),
            ("Collection value (USD)", "=SUMPRODUCT(Cards[Qty Owned],Cards[Price USD])+SUMPRODUCT(Cards[Foil Owned],Cards[Price USD Foil])" if cards else 0),
            ("Source", "Scryfall API. Card data and images (c) Wizards of the Coast.")]
    for i, (k, v) in enumerate(rows, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws.cell(row=i, column=2, value=v).alignment = Alignment(horizontal="left")
    ws.cell(row=8, column=2).number_format = '"$"#,##0.00'
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 28, 60

    cl_where, cl_args = (wsql[6:] if wsql else "1=1"), args
    _card_list_sheet(wb.create_sheet("Card List"), card_list_rows(cl_where, cl_args))

    _sheet(wb.create_sheet("Sets"),
           ["Set Code", "Set Name", "Set Type", "Release Date", "Cards in Set", "Cards in Catalog", "Copies Owned", "Scryfall Page"],
           [(s["code"].upper(), s["name"], s["set_type"], s["released_at"], s["card_count"], s["n"], s["owned"] or 0,
             s["scryfall_uri"]) for s in sets],
           {"Set Name": 34, "Set Type": 16, "Scryfall Page": 36}, "Sets", links=("Scryfall Page",))

    headers = ["Set Code", "Set Name", "Collector #", "Card Name", "Mana Cost", "Mana Value", "Type Line", "Rarity",
               "Colors", "Power", "Toughness", "Loyalty", "Oracle Text", "Artist", "Release Date", "Finishes",
               "Price USD", "Price USD Foil", "Price EUR", "Qty Owned", "Foil Owned", "Condition", "Location",
               "Notes", "Rules / Notes", "Image File", "Scryfall Page", "Scryfall ID"]
    _sheet(wb.create_sheet("Cards"), headers,
           [(c["set_code"].upper(), c["set_name"], c["collector_number"], c["name"], c["mana_cost"], c["cmc"],
             c["type_line"], (c["rarity"] or "").title(), c["colors"] or "C", c["power"], c["toughness"], c["loyalty"],
             c["oracle_text"], c["artist"], c["released_at"], c["finishes"], c["price_usd"], c["price_usd_foil"],
             c["price_eur"], c["qty"] or 0, c["foil_qty"] or 0, c["condition"] or "", c["location"] or "",
             c["notes"] or "", c["rules_notes"] or "", _img_rel(c), c["scryfall_uri"], c["id"]) for c in cards],
           {"Set Name": 26, "Card Name": 30, "Type Line": 30, "Oracle Text": 50, "Artist": 20, "Notes": 30,
            "Scryfall Page": 30, "Scryfall ID": 38, "Location": 16, "Rules / Notes": 30, "Image File": 45},
           "Cards", mine=("Qty Owned", "Foil Owned", "Condition", "Location", "Notes", "Rules / Notes"),
           money=("Price USD", "Price USD Foil"), links=("Scryfall Page",))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
