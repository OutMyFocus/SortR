"""Canadian store prices (what Commander Vault used to keep).

The weekly price check (ca_prices.py) saves Near Mint prices at Canadian stores in
data/vault_prices.json by itself. A card you own is priced with the store price of its
exact printing (set + collector number + foil) only, when the check found that printing.
The per-name prices (any printing of the card) are never used for a card whose printing
is known: a $15 retro frame Krenko is not the price of a Secret Lair Krenko.

Cards with no store price for their printing fall back to Scryfall's USD price of that
same printing, converted to CAD. The per-name prices are only for cards without a
printing (the Commander cards list, decklists).

A printing's price is only trusted when it was found with today's matching rules
(exact.RULES). Older ones might be another printing's, so they are left out until the
next price check has looked them up again.
"""

import json
import logging
import re
from datetime import datetime
from pathlib import Path

from . import exact, server_prices
from .database import Card

log = logging.getLogger(__name__)

STORE_NAMES = {"f2f": "Face to Face Games", "401": "401 Games", "myth": "The Mythic Store", "hob": "Hobbiesville",
               "cb": "Card Brawlers", "udc": "L'Univers de la Carte"}


class VaultPrices:
    def __init__(self, data: dict):
        self.date = data.get("date", "")
        self.checked = data.get("checked", "")      # when the whole check ran (2026-12-14T03:10:00)
        self.by_name = data.get("prices", {})       # name -> {store: [price, in_stock, foil_price]}
        self.by_printing = data.get("printings", {})  # "name|SET|cn|foil" -> [price, in_stock, store, date found]
        if not isinstance(self.by_name, dict):
            self.by_name = {}
        if not isinstance(self.by_printing, dict) or data.get("rules") != exact.RULES:
            self.by_printing = {}

    @classmethod
    def load(cls, path: Path) -> "VaultPrices | None":
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict):
            log.warning("data/%s is damaged, using Scryfall prices until the next price check.", path.name)
            return None
        return cls(data)

    def take(self, newer: "VaultPrices") -> None:
        """Become these newer prices, in place: every scanner that holds this object (the
        machine's, each phone's) prices with them from now on."""
        self.date, self.by_name, self.by_printing = newer.date, newer.by_name, newer.by_printing
        self.checked = getattr(newer, "checked", "")

    def line(self) -> str:
        """The pages' line about these prices: how fresh they are when the price watcher
        (price_watch.py) keeps them, else the day of the last whole check."""
        watch = getattr(self, "watch", None)
        age = watch.age() if watch is not None else None
        if age is None:
            return f"Canadian store prices, {self.date}"
        if 3300 <= age < 3720:      # (the watcher reads every card once an hour: the usual answer)
            return "Canadian store prices, every card checked in the last hour"
        if age < 5400:
            return f"Canadian store prices, every card checked in the last {max(2, round(age / 60) + 1)} minutes"
        if age < 2 * 86400:
            return f"Canadian store prices, some not checked for {round(age / 3600)} hours"
        return f"Canadian store prices, some not checked for {round(age / 86400)} days"

    def day(self) -> str:
        """The day of the whole check as 2026-12-14 ("" when the file doesn't say)."""
        if _DAY.match(str(self.checked or "")):
            return str(self.checked)[:10]
        try:       # an older file, or one from Commander Vault: only "Dec 14, 2026"
            return datetime.strptime(str(self.date), "%b %d, %Y").date().isoformat()
        except ValueError:
            return ""

    def price_date(self, card: Card, foil: bool) -> str:
        """The day the price that price() gives was found at the store: this printing's own
        day (the daily check of valuable cards finds some again between the weekly ones),
        else the day of the whole check."""
        row = self.printing(card, foil)
        if row and len(row) > 3 and _DAY.match(str(row[3] or "")):
            return str(row[3])[:10]
        return self.day()

    def printing(self, card: Card, foil: bool) -> list | None:
        """The price check's row for this exact printing: [price, in stock, store, ...]. On
        a sorter's Pi it is the site's row, so the sorter prices a card as the site does
        (server_prices.py)."""
        key = printing_key(card.name, card.set_code, card.collector_number, foil)
        row = server_prices.pick(key, self.by_printing.get(key))
        return row if isinstance(row, list) and _slot(row, 0) is not None and _slot(row, 0) > 0 else None

    def price(self, card: Card, foil: bool) -> tuple[float, str] | None:
        """Return (CAD price, where it's from), or None if no store has a price for this
        printing. A store that lists the printing but has none left still has its price:
        the source says so, because nobody can buy at that price today."""
        if row := self.printing(card, foil):
            store = row[2] if len(row) > 2 and row[2] else "Canadian store"
            return _slot(row, 0), f"{store}, this printing" + (", sold out there" if _slot(row, 1) == 0 else "")
        if card.set_code and card.collector_number:
            return None   # a known printing: never another printing's price
        return self.name_price(card.name, foil)

    def name_price(self, name: str, foil: bool) -> tuple[float, str] | None:
        """The price for a card name, any printing (for cards without a printing)."""
        stores = self.by_name.get(name) or self.by_name.get(name.split(" // ")[0]) or {}
        if not isinstance(stores, dict):
            return None
        slot = 2 if foil else 0
        # The same choice the pages make (ca_prices.main_price, caBest in vault.js): only
        # prices above $0 count, Face to Face Games first, then the cheapest store with the
        # card in stock. Foil prices have no stock flag, so they count as in stock.
        if (price := _slot(stores.get("f2f"), slot)) is not None and price > 0:
            return price, STORE_NAMES["f2f"]
        others = []
        for s, row in stores.items():
            if (price := _slot(row, slot)) is not None and price > 0:
                in_stock = True if foil else bool(_slot(row, 1))
                others.append((not in_stock, price, STORE_NAMES.get(s, s)))
        if not others:
            return None
        _, price, store = min(others)
        return price, store


def vault_line(vault) -> str:
    """The pages' line about the store prices (VaultPrices.line)."""
    return vault.line() if hasattr(vault, "line") else f"Canadian store prices, {getattr(vault, 'date', '')}"


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def printing_key(name: str, set_code: str, number: str, foil: bool) -> str:
    return f"{name}|{(set_code or '').upper()}|{number}|{1 if foil else 0}"


def _slot(row, i):
    """row[i] as a number, or None if the Vault left it out (a short row, null, or junk)."""
    try:
        value = row[i]
        return None if value is None else float(value)
    except (IndexError, TypeError, ValueError):
        return None
