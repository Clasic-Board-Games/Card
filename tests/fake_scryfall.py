"""A tiny stand-in for api.scryfall.com, used to test the app offline.
Serves two fictional sets ("Demo Realms") and generated placeholder images.
Run:  uvicorn tests.fake_scryfall:app --port 9100"""
import io, json, random, re
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageDraw

BASE = "http://127.0.0.1:9100"
app = FastAPI()
COLORS = {"W": (240, 230, 190), "U": (70, 120, 200), "B": (70, 65, 70), "R": (200, 70, 50), "G": (60, 140, 70)}
SETS = [
    {"object": "set", "code": "dm1", "name": "Demo Realms", "set_type": "expansion", "released_at": "2026-01-01",
     "card_count": 7, "digital": False, "icon_svg_uri": "", "scryfall_uri": "https://scryfall.com/sets/dm1"},
    {"object": "set", "code": "dm2", "name": "Demo Realms: Echoes", "set_type": "expansion", "released_at": "2026-06-01",
     "card_count": 4, "digital": False, "parent_set_code": "dm1", "icon_svg_uri": "", "scryfall_uri": "https://scryfall.com/sets/dm2"},
    {"object": "set", "code": "dmt", "name": "Demo Realms Tokens", "set_type": "token", "released_at": "2026-01-01",
     "card_count": 0, "digital": False, "icon_svg_uri": "", "scryfall_uri": ""},
]


def uris(cid, i):
    u = {k: f"{BASE}/img/{cid}/{i}.jpg" for k in ("small", "normal", "large")}
    u["png"] = f"{BASE}/img/{cid}/{i}.png"
    return u


def mk(set_code, num, name, cost, cmc, tl, rarity, colors, text, pt=None, usd=None, faces=None, oracle=None):
    cid = f"00000000-0000-4000-8000-{set_code}{num:09d}"[:36]
    sname = next(s["name"] for s in SETS if s["code"] == set_code)
    c = {"object": "card", "id": cid, "oracle_id": oracle or f"oracle-{name}", "set": set_code, "set_name": sname,
         "collector_number": str(num), "name": name, "cmc": cmc, "rarity": rarity, "colors": colors,
         "color_identity": colors, "artist": "Demo Artist", "released_at": "2026-01-01", "lang": "en",
         "finishes": ["nonfoil", "foil"], "legalities": {"standard": "legal", "modern": "legal", "vintage": "legal"},
         "prices": {"usd": usd, "usd_foil": f"{float(usd) * 2:.2f}" if usd else None, "eur": None},
         "scryfall_uri": f"https://scryfall.com/card/{set_code}/{num}"}
    if faces:
        c["card_faces"] = [{"name": n, "mana_cost": mc, "type_line": t, "oracle_text": o, "colors": colors,
                            "image_uris": uris(cid, i)}
                           for i, (n, mc, t, o) in enumerate(faces)]
    else:
        c.update(mana_cost=cost, type_line=tl, oracle_text=text,
                 image_uris=uris(cid, 0))
        if pt:
            c["power"], c["toughness"] = pt
    return c


CARDS = [
    mk("dm1", 1, "Dawnward Sentinel", "{1}{W}", 2, "Creature — Human Soldier", "common", ["W"], "Vigilance", ("2", "2"), "0.05"),
    mk("dm1", 2, "Tidecaller Adept", "{U}{U}", 2, "Creature — Merfolk Wizard", "uncommon", ["U"], "When this enters, draw a card.", ("1", "3"), "0.25"),
    mk("dm1", 3, "Gravesong Ritual", "{2}{B}", 3, "Sorcery", "common", ["B"], "Return target creature card from your graveyard to your hand.", None, "0.10"),
    mk("dm1", 4, "Emberstorm Drake", "{3}{R}{R}", 5, "Creature — Dragon", "rare", ["R"], "Flying, haste", ("4", "4"), "3.50"),
    mk("dm1", 5, "Thornwild Elder", "{2}{G}{G}", 4, "Creature — Elf Druid", "mythic", ["G"], "{T}: Add {G}{G}.", ("3", "3"), "12.00"),
    mk("dm1", 6, "Moonlit Wanderer // Moonfang Hunter", None, 3, None, "rare", ["G"], None, None, "1.75",
       faces=[("Moonlit Wanderer", "{2}{G}", "Creature — Human Werewolf", "At the beginning of each upkeep, transform."),
              ("Moonfang Hunter", "", "Creature — Werewolf", "Trample")]),
    mk("dm1", 7, "Wayfarer's Compass", "{1}", 1, "Artifact", "uncommon", [], "{T}: Scry 1.", None, "0.30"),
    mk("dm2", 1, "Dawnward Sentinel", "{1}{W}", 2, "Creature — Human Soldier", "common", ["W"], "Vigilance", ("2", "2"), "0.08", oracle="oracle-Dawnward Sentinel"),
    mk("dm2", 2, "Mirrorpool Sage", "{1}{U}{U}", 3, "Creature — Sphinx", "rare", ["U"], "Flying. Spells you cast cost {1} less.", ("2", "3"), "6.25"),
    mk("dm2", 3, "Ashen Reprisal", "{1}{R}", 2, "Instant", "common", ["R"], "Ashen Reprisal deals 3 damage to any target.", None, "0.15"),
    mk("dm2", 4, "Verdant Reunion", "{G}{W}", 2, "Instant", "uncommon", ["G", "W"], "You gain 4 life. Draw a card.", None, "0.40"),
]
BY_ID = {c["id"]: c for c in CARDS}


def lst(data, has_more=False, nxt=None):
    d = {"object": "list", "data": data, "has_more": has_more, "total_cards": len(data)}
    if nxt:
        d["next_page"] = nxt
    return d


def check_headers(req: Request):
    assert req.headers.get("user-agent", "").startswith("PersonalMTGCatalog"), "missing User-Agent"


@app.get("/sets")
def sets(request: Request):
    check_headers(request)
    return lst(SETS)


@app.get("/cards/search")
def search(request: Request, q: str, page: int = 1):
    check_headers(request)
    m = re.search(r"(?:e|set):(\w+)", q)
    if m:
        hits = [c for c in CARDS if c["set"] == m.group(1)]
    elif q.startswith("oracleid:"):
        oid = q.split()[0][9:]
        hits = [c for c in CARDS if c["oracle_id"] == oid]
    else:
        terms = q.lower().split()
        hits = [c for c in CARDS if all(t in json.dumps(c).lower() for t in terms)]
    if not hits:
        return JSONResponse({"object": "error", "status": 404, "details": "Your query didn't match any cards."}, 404)
    # paginate 4 per page to exercise next_page handling
    chunk = hits[(page - 1) * 4: page * 4]
    more = page * 4 < len(hits)
    d = lst(chunk, more, f"{BASE}/cards/search?q={q}&page={page + 1}" if more else None)
    d["total_cards"] = len(hits)
    return d


@app.get("/cards/autocomplete")
def autocomplete(q: str):
    return {"object": "catalog", "data": sorted({c["name"] for c in CARDS if q.lower() in c["name"].lower()})}


@app.get("/cards/named")
def named(fuzzy: str):
    for c in CARDS:
        if fuzzy.lower() in c["name"].lower():
            return c
    return JSONResponse({"object": "error", "status": 404, "details": "No card found."}, 404)


@app.get("/cards/random")
def rnd():
    return random.choice(CARDS)


@app.post("/cards/collection")
async def collection(request: Request):
    ids = (await request.json())["identifiers"]
    found = []
    for i in ids:
        for c in CARDS:
            if c["id"] == i.get("id") or (c["set"] == i.get("set") and c["collector_number"] == i.get("collector_number")) \
                    or (i.get("name", "").lower() == c["name"].lower()):
                found.append(c)
                break
    return {"object": "list", "data": found, "not_found": []}


@app.get("/cards/{cid}/rulings")
def rulings(cid: str):
    return lst([{"published_at": "2026-01-01", "comment": f"Sample ruling for {BY_ID[cid]['name']}."}])


@app.get("/cards/{cid}")
def card(cid: str):
    return BY_ID.get(cid) or JSONResponse({"object": "error", "status": 404, "details": "Not found"}, 404)


@app.get("/bulk-data/default-cards")
def bulk_info():
    return {"object": "bulk_data", "type": "default_cards", "updated_at": "2026-12-07T09:00:00Z",
            "size": 12345, "download_uri": f"{BASE}/bulk/default-cards.json"}


@app.get("/bulk/default-cards.json")
def bulk_file():
    body = "[\n" + ",\n".join(json.dumps(c) for c in CARDS) + "\n]\n"
    return Response(body, media_type="application/json")


@app.get("/img/{cid}/{face}.{ext}")
def img(cid: str, face: int, ext: str):
    c = BY_ID[cid]
    f = c["card_faces"][face] if "card_faces" in c else c
    col = COLORS.get(c["colors"][0], (170, 170, 175)) if len(c["colors"]) == 1 else ((200, 170, 60) if c["colors"] else (170, 170, 175))
    im = Image.new("RGB", (488, 680), (20, 20, 20))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((18, 18, 470, 662), 18, fill=col)
    d.rectangle((40, 40, 448, 80), fill=(235, 230, 215)); d.text((50, 52), f["name"], fill=(0, 0, 0))
    random.seed(cid + str(face))
    d.rectangle((40, 95, 448, 380), fill=tuple(random.randint(40, 200) for _ in range(3)))
    d.text((170, 230), "SAMPLE ART", fill=(255, 255, 255))
    d.rectangle((40, 395, 448, 430), fill=(235, 230, 215)); d.text((50, 405), f["type_line"], fill=(0, 0, 0))
    d.rectangle((40, 440, 448, 620), fill=(245, 240, 228)); d.text((50, 455), (f.get("oracle_text") or "")[:60], fill=(0, 0, 0))
    d.text((50, 635), f"{c['set'].upper()} #{c['collector_number']}  DEMO PLACEHOLDER", fill=(0, 0, 0))
    d.text((40, 666), "Illus. Demo Artist   (c) Demo  (artist/copyright line in the border)", fill=(255, 255, 255))
    buf = io.BytesIO()
    if ext == "png":
        im.resize((745, 1040)).save(buf, "PNG")
        return Response(buf.getvalue(), media_type="image/png")
    im.save(buf, "JPEG", quality=88)
    return Response(buf.getvalue(), media_type="image/jpeg")
