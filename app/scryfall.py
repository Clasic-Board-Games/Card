"""Small, polite Scryfall API client (https://scryfall.com/docs/api).

* One shared client for the whole app, so web requests and background jobs
  share the same rate limit (100 ms between api.scryfall.com calls).
* Sends a User-Agent and Accept header as Scryfall asks.
* Backs off on HTTP 429.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import requests

API = os.environ.get("SCRYFALL_API", "https://api.scryfall.com").rstrip("/")
USER_AGENT = os.environ.get("SCRYFALL_USER_AGENT", "PersonalMTGCatalog/2.0")
API_DELAY = float(os.environ.get("SCRYFALL_DELAY", "0.1"))


class ScryfallError(Exception):
    def __init__(self, status: int, details: str):
        super().__init__(details)
        self.status, self.details = status, details


class Scryfall:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json;q=0.9,*/*;q=0.8"})
        self._lock = threading.Lock()
        self._last = 0.0

    def _wait(self):
        with self._lock:
            gap = time.monotonic() - self._last
            if gap < API_DELAY:
                time.sleep(API_DELAY - gap)
            self._last = time.monotonic()

    def get(self, path_or_url: str, params: dict | None = None) -> dict:
        url = path_or_url if path_or_url.startswith("http") else f"{API}{path_or_url}"
        for attempt in range(5):
            self._wait()
            r = self.s.get(url, params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                    raise ScryfallError(r.status_code, body.get("details", r.text[:200]))
                except ValueError:
                    raise ScryfallError(r.status_code, r.text[:200])
            return r.json()
        raise ScryfallError(429, "Scryfall is rate-limiting us, try again in a minute.")

    # ---- endpoints -------------------------------------------------------
    def sets(self) -> list[dict]:
        return self.get("/sets")["data"]

    def search(self, q: str, page: int = 1, unique: str = "cards", order: str = "name",
               include_extras: bool = False) -> dict:
        """Full Scryfall search syntax: https://scryfall.com/docs/syntax. Returns a list object."""
        try:
            return self.get("/cards/search", {"q": q, "page": page, "unique": unique, "order": order,
                                              "include_extras": str(include_extras).lower()})
        except ScryfallError as e:
            if e.status == 404:  # "no cards found" is a 404 on Scryfall
                return {"data": [], "total_cards": 0, "has_more": False, "warnings": [e.details]}
            raise

    def search_all(self, q: str, **kw):
        """Yield every card for a query, following next_page."""
        page = self.search(q, **kw)
        while True:
            yield from page.get("data", [])
            if not page.get("has_more"):
                break
            page = self.get(page["next_page"])

    def set_cards(self, code: str):
        yield from self.search_all(f"e:{code}", unique="prints", order="set", include_extras=True)

    def autocomplete(self, q: str) -> list[str]:
        return self.get("/cards/autocomplete", {"q": q}).get("data", [])

    def card(self, card_id: str) -> dict:
        return self.get(f"/cards/{card_id}")

    def named(self, fuzzy: str) -> dict:
        return self.get("/cards/named", {"fuzzy": fuzzy})

    def random(self, q: str | None = None) -> dict:
        return self.get("/cards/random", {"q": q} if q else None)

    def rulings(self, card_id: str) -> list[dict]:
        return self.get(f"/cards/{card_id}/rulings").get("data", [])

    def collection(self, identifiers: list[dict]) -> dict:
        """POST /cards/collection: up to 75 identifiers per call."""
        self._wait()
        r = self.s.post(f"{API}/cards/collection", json={"identifiers": identifiers}, timeout=60)
        r.raise_for_status()
        return r.json()

    def bulk_info(self, kind: str = "default_cards") -> dict:
        return self.get(f"/bulk-data/{kind.replace('_', '-')}")

    def download(self, url: str, dest: Path) -> bool:
        """Download a file (image or bulk data) to dest. Skips files we already have."""
        if dest.exists() and dest.stat().st_size > 0:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        for attempt in range(4):
            r = self.s.get(url, timeout=600, stream=True, headers={"Accept": "*/*"})
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
            tmp.replace(dest)
            return True
        raise ScryfallError(429, f"Could not download {url}")


client = Scryfall()
