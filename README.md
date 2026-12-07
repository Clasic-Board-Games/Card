# MTG Catalog (web app)

![Set view](docs/screenshots/set.png)

A personal Magic: The Gathering catalog that runs on your own computer in Docker and is used from your browser.

- **Browse every set** and import the ones you want, or import every card at once from Scryfall's daily bulk file.
- **Card grids with images** for each set. Click a card for full details, both faces of double-faced cards, prices, format legality and rulings.
- **Track your collection**: quick + / − buttons on every card, plus foil count, condition, binder location and notes. Cards you own are outlined in green.
- **Search** your own catalog (name, type, rules text, set, color, rarity, owned), or search **all of Scryfall** with their full search syntax (for example `t:dragon c:r cmc<=5`). Opening a result adds it to your catalog.
- **Jump to a card** box with autocomplete, and a Random card button.
- **Card packs**: a zip with `card_list.xlsx` (one row per card: Card Name, Mana Cost, Mana Value, Type Line, Rarity, Colors, Power, Toughness, Loyalty, Oracle Text, Image File, Rules / Notes) and an `images/` folder with one picture per card named after it, like `ember-drake.png` (745×1040 PNG, standard or no-border style). Build one for a set, for the cards you own, or for the whole catalog.
- **Rules / notes per card**: write house rules or how you play a card differently on its page. They're shared by every printing of that card and appear in every export.
- **Excel export** of the full catalog, one set, or just what you own, with collection totals and value. **CSV backup and import** for your collection.
- **Images are saved locally**, one folder per set, the first time you view a card. Or click "Save all images for this set".
- Your collection is stored separately from card data, so refreshing prices or re-importing sets never erases it.

## Run it

1. Install **Docker Desktop** (Windows or Mac) from https://www.docker.com/products/docker-desktop/, or Docker Engine on Linux.
2. Unzip this folder, open a terminal in it, and run:

   ```
   docker compose up -d --build
   ```

3. Open **http://localhost:47390**. The set list downloads automatically on first start (a few seconds).
4. Click **Import** next to a set, then **Open** it.

To stop it: `docker compose down`. To update after changing files: `docker compose up -d --build`.

## Install on a Linux server (Ubuntu / Debian)

```bash
# 1. Install Docker (skip if `docker --version` already works)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker

# 2. Get the app
sudo apt-get install -y git
sudo mkdir -p /opt/mtg-catalog && sudo chown $USER /opt/mtg-catalog
git clone https://github.com/Clasic-Board-Games/card /opt/mtg-catalog
cd /opt/mtg-catalog

# 3. Start it (restarts automatically after reboots)
docker compose up -d --build

# 4. Allow the port through the firewall, if ufw is on
sudo ufw allow 47390/tcp
```

Then open `http://<server-ip>:47390` from any computer on your network.

Update later with `cd /opt/mtg-catalog && git pull && docker compose up -d --build`. Your data in `/opt/mtg-catalog/data` is kept. Check logs with `docker compose logs -f`.

The app has no login, so keep it on your home network or behind a VPN. Don't forward this port to the internet.

## Where your data lives

Everything is in the `data/` folder next to `docker-compose.yml`:

```
data/
├── catalog.db                    # cards, sets and YOUR collection (SQLite)
├── images/
│   ├── DMU - Dominaria United/
│   │   ├── archangel-of-wrath.png
│   │   └── ...
│   └── ...
└── bulk/default_cards.json       # only if you used "Import every card"
```

Back up `data/catalog.db` (or use **My Collection → Backup as CSV**) to keep your collection safe.

## Spreadsheet and image format

**Card List** (in card packs, and as a sheet in every Excel export) has one row per card name:

| Column | Example |
|---|---|
| Card Name | Emberstorm Drake |
| Mana Cost | {3}{R}{R} |
| Mana Value | 5 |
| Type Line | Creature — Dragon |
| Rarity | Rare |
| Colors | Red (multicolor cards read `Green/White`, colorless cards `Colorless`) |
| Power / Toughness / Loyalty | 4 / 4 / (blank) |
| Oracle Text | Flying, haste |
| Image File | emberstorm-drake.png |
| Rules / Notes | your own notes, if anything differs from the classic way to play |
| Set, Collector #, Qty Owned | which printing was used, and how many copies you own across all printings |

**Image names** are the card name in lower case with dashes: `Emberstorm Drake` → `emberstorm-drake.png`, `Wayfarer's Compass` → `wayfarers-compass.png`, `Æther Vial` → `aether-vial.png`.

**Duplicates** (the same card printed in many sets):
- In a card pack there is one row and one image per card name. The printing you own is used (the one with the most copies), otherwise the newest printing.
- In the `data/images/<SET>` folders each set keeps its own image under the same name, so `DMU - Dominaria United/forest.png` and `BRO - The Brothers' War/forest.png` can both exist. If a single set has several printings with the same name (basic lands, alternate art), the collector number is added: `forest-277.png`, `forest-278.png`.
- Double-faced cards get two images: `name.png` (front) and `name-back.png`.
- If two *different* cards would end up with the same file name, the second one gets `-2`.

The full **Cards** sheet in the Excel export still has one row per printing, with an `Image File` column showing where each printing's image is stored.

## Card styles: "No border"

Every card can be shown and exported in two styles:

- **Standard**: the full scan from Scryfall.
- **No border**: the same card with the plain outer border trimmed off. The name, mana cost, art, type line, rules text and power/toughness stay exactly as printed. On newer cards the artist and copyright line is printed in the bottom border, so that strip is kept and only the plain border below it is removed.

Switch styles with the buttons above the image on any card page, or choose the style when you build a card pack. Set `CARD_STYLE: noborder` in `docker-compose.yml` to make it the default everywhere. Trimmed images are saved as PNG in a `noborder/` folder inside each set's image folder. The card data (Card Name, Mana Cost, Mana Value, Type Line, Rarity, Colors, Power, Toughness, Loyalty, Oracle Text) is the same in both styles.

## Settings

Change these in `docker-compose.yml`, then run `docker compose up -d`:

| Setting | Default | Meaning |
|---|---|---|
| `MTG_PORT` | `47390` | Port the app is reachable on. Put `MTG_PORT=12345` in a `.env` file next to `docker-compose.yml` to change it. |
| `IMAGE_SIZE` | `png` | `png` (745×1040 PNG, about 1 MB each), `large` (672×936 JPG), `normal` (488×680), `small` (146×204) or `border_crop`. |
| `CARD_STYLE` | `standard` | `standard` or `noborder`: the default image style for card pages, grids and card packs. |
| `LAZY_IMAGES` | `1` | `1` saves each image the first time it is viewed. `0` shows images straight from Scryfall and only saves them when you click "Save all images". |

## How it uses Scryfall

It uses Scryfall's free public API (https://scryfall.com/docs/api). No account or key is needed.

| Feature | Scryfall endpoint |
|---|---|
| Set list | `GET /sets` |
| Import a set | `GET /cards/search?q=e:CODE&unique=prints` (all pages) |
| Import everything | `GET /bulk-data/default-cards`, then the daily bulk file (about 500 MB, streamed) |
| Search all of Scryfall | `GET /cards/search` with their [search syntax](https://scryfall.com/docs/syntax) |
| Autocomplete | `GET /cards/autocomplete` |
| Jump to card | `GET /cards/named?fuzzy=` |
| Random card | `GET /cards/random` |
| Rulings | `GET /cards/:id/rulings` (cached for 7 days) |
| CSV import of unknown cards | `POST /cards/collection` (75 cards per call) |

It follows their guidelines: a User-Agent and Accept header on every call, at least 100 ms between API calls shared across the whole app, backing off when rate-limited, local caching of all data, and the bulk file instead of thousands of requests for full imports. Card images are shown uncropped with the Scryfall/Wizards credit in the footer.

## Size and time for "everything"

As of late 2026 that's roughly 100,000+ English paper printings. The bulk import itself takes a few minutes. Saving every image at the default `png` size is roughly 100 GB and many hours (at `large` JPG, around 15 to 25 GB). Lazy image saving (the default) means you only store images for cards you actually look at.

## CSV import format

A header row, then one card per row. Use either `scryfall_id`, or `set_code` + `collector_number`, or just `name`:

```
set_code,collector_number,name,qty,foil_qty,condition,location,notes
dmu,1,,2,0,NM,Binder 1,
,,Lightning Bolt,4,0,LP,Deck box,
```

The **Backup as CSV** file uses the same format, so it can be imported straight back.

## Running without Docker

```
pip install -r requirements.txt
uvicorn app.main:app --port 47390
```

Data goes into `./data` (set `DATA_DIR` to change it).

## Legal

Card data and images are from Scryfall. Magic: The Gathering and all card images are © Wizards of the Coast. For personal, non-commercial use only. Don't host this publicly or redistribute the images.

## Command-line version

`cli/` has the original stand-alone script, which builds an Excel workbook and image folders without the web app. See [cli/README.md](cli/README.md).

## Testing without internet

`tests/fake_scryfall.py` is a small stand-in for the Scryfall API with two made-up sets and placeholder images:

```
uvicorn tests.fake_scryfall:app --port 9100
SCRYFALL_API=http://127.0.0.1:9100 uvicorn app.main:app --port 47390
```

The screenshots in `docs/` were taken this way, so they show placeholder cards.
