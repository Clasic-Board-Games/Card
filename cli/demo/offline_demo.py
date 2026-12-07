"""Offline demo: runs mtg_catalog.py against a fake Scryfall with two fictional
sets and generated placeholder images. Used to show the output layout when the
real API can't be reached. Not needed for normal use."""
import sys, random
from pathlib import Path
from PIL import Image, ImageDraw
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mtg_catalog as mc

COLORS = {"W": (240, 230, 190), "U": (70, 120, 200), "B": (60, 55, 60), "R": (200, 70, 50),
          "G": (60, 140, 70), "C": (170, 170, 175)}

def card(set_code, set_name, num, name, cost, cmc, type_line, rarity, colors, text,
         pt=None, usd=None, faces=None, rel="2026-01-01"):
    cid = f"demo-{set_code}-{num}"
    c = {"id": cid, "set": set_code, "set_name": set_name, "collector_number": str(num),
         "name": name, "cmc": cmc, "rarity": rarity, "colors": colors, "color_identity": colors,
         "artist": "Demo Artist", "released_at": rel, "lang": "en", "finishes": ["nonfoil", "foil"],
         "prices": {"usd": usd, "usd_foil": f"{float(usd) * 2:.2f}" if usd else None, "eur": None},
         "scryfall_uri": f"https://scryfall.com/card/{set_code}/{num}",}
    if faces:
        c["card_faces"] = []
        for i, (fname, fcost, ftype, ftext) in enumerate(faces):
            c["card_faces"].append({"name": fname, "mana_cost": fcost, "type_line": ftype,
                                    "oracle_text": ftext, "colors": colors,
                                    "image_uris": {"normal": f"fake://{cid}/{i}/{fname}"}})
    else:
        c.update({"mana_cost": cost, "type_line": type_line, "oracle_text": text,
                  "image_uris": {"normal": f"fake://{cid}/0/{name}"}})
        if pt:
            c["power"], c["toughness"] = pt
    return c

S1, S2 = ("dm1", "Demo Realms"), ("dm2", "Demo Realms: Echoes")
CARDS = {
 "dm1": [
  card(*S1, 1, "Dawnward Sentinel", "{1}{W}", 2, "Creature — Human Soldier", "common", ["W"], "Vigilance", ("2", "2"), "0.05"),
  card(*S1, 2, "Tidecaller Adept", "{U}{U}", 2, "Creature — Merfolk Wizard", "uncommon", ["U"], "When this enters, draw a card.", ("1", "3"), "0.25"),
  card(*S1, 3, "Gravesong Ritual", "{2}{B}", 3, "Sorcery", "common", ["B"], "Return target creature card from your graveyard to your hand.", None, "0.10"),
  card(*S1, 4, "Emberstorm Drake", "{3}{R}{R}", 5, "Creature — Dragon", "rare", ["R"], "Flying, haste", ("4", "4"), "3.50"),
  card(*S1, 5, "Thornwild Elder", "{2}{G}{G}", 4, "Creature — Elf Druid", "mythic", ["G"], "{T}: Add {G}{G}.", ("3", "3"), "12.00"),
  card(*S1, 6, "Moonlit Wanderer // Moonfang Hunter", None, 3, None, "rare", ["G"], None, None, "1.75",
       faces=[("Moonlit Wanderer", "{2}{G}", "Creature — Human Werewolf", "At the beginning of each upkeep, transform if no spells were cast last turn."),
              ("Moonfang Hunter", "", "Creature — Werewolf", "Trample")]),
  card(*S1, 7, "Wayfarer's Compass", "{1}", 1, "Artifact", "uncommon", [], "{T}: Scry 1.", None, "0.30"),
 ],
 "dm2": [
  card(*S2, 1, "Echo of the Sentinel", "{W}", 1, "Creature — Spirit", "common", ["W"], "Flying", ("1", "1"), "0.05", rel="2026-06-01"),
  card(*S2, 2, "Mirrorpool Sage", "{1}{U}{U}", 3, "Creature — Sphinx", "rare", ["U"], "Flying. Spells you cast cost {1} less.", ("2", "3"), "6.25", rel="2026-06-01"),
  card(*S2, 3, "Ashen Reprisal", "{1}{R}", 2, "Instant", "common", ["R"], "Ash Reprisal deals 3 damage to any target.", None, "0.15", rel="2026-06-01"),
  card(*S2, 4, "Verdant Reunion", "{G}{W}", 2, "Instant", "uncommon", ["G", "W"], "Gain 4 life. Draw a card.", None, "0.40", rel="2026-06-01"),
 ],
}
SETS = [
 {"code": "dm1", "name": "Demo Realms", "set_type": "expansion", "released_at": "2026-01-01", "card_count": 7,
  "digital": False, "icon_svg_uri": "https://svgs.scryfall.io/sets/default.svg", "scryfall_uri": "https://scryfall.com/sets/dm1"},
 {"code": "dm2", "name": "Demo Realms: Echoes", "set_type": "expansion", "released_at": "2026-06-01", "card_count": 4,
  "digital": False, "parent_set_code": "dm1", "icon_svg_uri": "https://svgs.scryfall.io/sets/default.svg", "scryfall_uri": "https://scryfall.com/sets/dm2"},
]

class FakeScryfall(mc.Scryfall):
    def sets(self): return SETS
    def set_cards(self, code): return CARDS[code]
    def download(self, url, dest):
        if dest.exists(): return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        _, _, cid, face, name = url.split("/", 4)
        c = next(c for v in CARDS.values() for c in v if c["id"] == cid)
        col = COLORS[c["colors"][0]] if len(c["colors"]) == 1 else ((200, 170, 60) if c["colors"] else COLORS["C"])
        im = Image.new("RGB", (488, 680), (20, 20, 20))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((18, 18, 470, 662), 18, fill=col)
        d.rectangle((40, 40, 448, 80), fill=(235, 230, 215))
        d.text((50, 52), name, fill=(0, 0, 0))
        random.seed(cid + face)
        d.rectangle((40, 95, 448, 380), fill=tuple(random.randint(40, 200) for _ in range(3)))
        d.text((170, 230), "SAMPLE ART", fill=(255, 255, 255))
        d.rectangle((40, 395, 448, 430), fill=(235, 230, 215))
        d.text((50, 405), c.get("type_line") or c["card_faces"][int(face)]["type_line"], fill=(0, 0, 0))
        d.rectangle((40, 440, 448, 620), fill=(245, 240, 228))
        d.text((50, 455), (c.get("oracle_text") or c["card_faces"][int(face)]["oracle_text"])[:60], fill=(0, 0, 0))
        d.text((50, 635), f"{c['set'].upper()} #{c['collector_number']}  DEMO PLACEHOLDER", fill=(0, 0, 0))
        im.save(dest, quality=88)
        return True

if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "demo_output"
    client = FakeScryfall(Path(out) / ".cache")
    sys.exit(mc.main(["--sets", "dm1", "dm2", "--embed-thumbs", "--out", out, "--xlsx", "mtg_catalog_SAMPLE.xlsx"], client=client))
