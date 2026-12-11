"""Decide which bin a card goes into. Set the bins on the Bins page (sort_rules.py);
without saved rules they're the price bins in config.py."""

from . import config, sort_rules
from .database import Card
from .vault_prices import VaultPrices

# Which Scryfall price is this copy's: the price of its own finish only. A non-foil copy is
# never priced as a foil or the other way round. The one exception is a printing that was
# never made in the finish you picked (Scryfall's "finishes" say so): a foil-only promo
# scanned with Foil off, or an etched-only card marked Foil, gets the price of the finish
# that printing really comes in.
_OWN = {False: "usd", True: "usd_foil"}
_MADE_AS = [("nonfoil", "usd", "non-foil price"), ("foil", "usd_foil", "foil price"),
            ("etched", "usd_etched", "etched price")]


def _usd(prices: dict, key: str) -> float | None:
    try:
        value = prices.get(key)
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def _pick_usd(prices: dict, foil: bool, finishes: list | None = None) -> tuple[float | None, str]:
    """(USD price of this finish, note). Another finish's price only when `finishes` shows
    the printing was never made in this one."""
    if (usd := _usd(prices, _OWN[foil])) is not None:
        return usd, ""
    if foil and (not finishes or "foil" not in finishes) and (usd := _usd(prices, "usd_etched")) is not None:
        return usd, "etched price"   # an etched foil is the foil of its printing
    want = "foil" if foil else "nonfoil"
    if finishes and want not in finishes and not (foil and "etched" in finishes):
        for finish, key, note in _MADE_AS:
            if finish in finishes and (usd := _usd(prices, key)) is not None:
                return usd, f"{note}, the only finish this printing comes in"
    return None, ""


def card_price(card: Card, foil: bool, vault: VaultPrices | None = None, live=None) -> tuple[float | None, str]:
    """Return (price in CAD, where it came from). Price is None if nobody has one.

    Order: the Canadian store price of this exact printing (set, collector number and
    finish), then today's Scryfall price of this printing (if live lookups are on and the
    card has been fetched), then the Scryfall price saved in the database. Every one of
    them is for this printing only: a price of another printing of the same card is never
    used.
    """
    if vault and (found := vault.price(card, foil)):
        return found
    usd, note, source = None, "", ""
    finishes = live.finishes(card.id) if live and hasattr(live, "finishes") else None
    if live and (prices := live.prices(card.id)):
        usd, note = _pick_usd(prices, foil, finishes)
        source = "Scryfall today"
    if usd is None:
        usd, note = _pick_usd({"usd": card.price_usd, "usd_foil": card.price_usd_foil}, foil, finishes)
        source = "Scryfall"
    if usd is None:
        return None, ""
    rate = config.USD_TO_CAD
    return round(usd * rate, 2), f"{source} US price × {rate:.2f}{', ' + note if note else ''}"


def bin_for(card: Card, foil: bool, price: float | None, rules: dict | None = None, copy: int | None = None,
            live=None) -> tuple[int, str]:
    """Return (bin number, bin name) for a card whose price you already know. Pass the
    rules (sort_rules.load()) when doing many cards, so they're looked up once. `copy`:
    which copy of the card this is (for "copies beyond N"), if known."""
    return sort_rules.pick(card, foil, price, rules, copy=copy, live=live)


def bin_for_price(price: float | None) -> tuple[int, str]:
    """The config.py price bins only (ignores the Bins page)."""
    if price is None:
        return config.NO_PRICE_BIN
    for number, label, minimum in config.PRICE_BINS:
        if price >= minimum:
            return number, label
    return config.NO_PRICE_BIN


def choose_bin(card: Card, foil: bool = False, vault: VaultPrices | None = None, live=None,
               collection=None) -> tuple[int, str]:
    """Return (bin number, bin label) for this card, by the rules on the Bins page. With
    `collection` (the file it's about to be saved into), "copies beyond N" counts the
    copies already there."""
    copy = None
    if collection is not None and sort_rules.uses(sort_rules.load(), "copies"):
        copy = sort_rules.owned_counts(collection).get(sort_rules.name_key(card.name), 0) + 1
    return bin_for(card, foil, card_price(card, foil, vault, live)[0], copy=copy, live=live)
