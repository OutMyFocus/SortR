"""Decide which bin a card goes into. Set the bins on the Bins page (sort_rules.py);
without saved rules they're the price bins in config.py."""

import time

from . import config, exchange, region, server_prices, sort_rules
from .database import Card
from .vault_prices import VaultPrices

_SITE_ONLY = VaultPrices({})    # no prices of its own: only what the site sent (server_prices.py)

# Which Scryfall price is this copy's: the price of its own finish only. A non-foil copy is
# never priced as a foil or the other way round. The one exception is a printing that was
# never made in the finish you picked (Scryfall's "finishes" say so): a foil-only promo
# scanned with Foil off, or an etched-only card marked Foil, gets the price of the finish
# that printing really comes in.
_MADE_AS = [("nonfoil", "", "non-foil price"), ("foil", "_foil", "foil price"),
            ("etched", "_etched", "etched price")]


def _money(prices: dict, key: str) -> float | None:
    try:
        value = prices.get(key)
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def _usd(prices: dict, key: str) -> float | None:
    return _money(prices, key)


def _pick(prices: dict, foil: bool, finishes: list | None = None, cur: str = "usd") -> tuple[float | None, str]:
    """(price of this finish in `cur` ("usd" for TCGplayer, "eur" for Cardmarket), note).
    Another finish's price only when `finishes` shows the printing was never made in this one."""
    if (value := _money(prices, cur + ("_foil" if foil else ""))) is not None:
        return value, ""
    if foil and (not finishes or "foil" not in finishes) and (value := _money(prices, cur + "_etched")) is not None:
        return value, "etched price"   # an etched foil is the foil of its printing
    want = "foil" if foil else "nonfoil"
    if finishes and want not in finishes and not (foil and "etched" in finishes):
        for finish, suffix, note in _MADE_AS:
            if finish in finishes and (value := _money(prices, cur + suffix)) is not None:
                return value, f"{note}, the only finish this printing comes in"
    return None, ""


def _pick_usd(prices: dict, foil: bool, finishes: list | None = None) -> tuple[float | None, str]:
    return _pick(prices, foil, finishes, "usd")


def card_price(card: Card, foil: bool, vault: VaultPrices | None = None, live=None,
               place: dict | None = None) -> tuple[float | None, str]:
    """Return (price in the account's own money, where it came from). Price is None if
    nobody has one. Which money and which source depend on where the account is (region.py).

    Canada (the default): the Canadian store price of this exact printing (set, collector
    number and finish), then today's Scryfall price of this printing (if live lookups are on
    and the card has been fetched), then the Scryfall price saved in the database.
    Europe: Cardmarket's price of this printing first (Scryfall carries it), then the US one.
    Everywhere else: the US (TCGplayer) price of this printing, in the local money.
    Every one of them is for this printing only: a price of another printing of the same
    card is never used.

    `place` is region.current(), for a caller that prices a whole collection and has looked
    it up already: finding it again for every card was 40 % of the time a collection of
    8,000 cards took to load.
    """
    return card_price_dated(card, foil, vault, live, place)[:2]


def _day(seconds: float | None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(seconds)) if seconds else ""


def card_price_dated(card: Card, foil: bool, vault: VaultPrices | None = None, live=None,
                     place: dict | None = None) -> tuple[float | None, str, str]:
    """card_price(), and the day that price is from as 2026-12-14: the day the store was
    asked, or the day Scryfall gave it. "" when nobody noted the day (the price saved with
    the card database, which is as old as the database's last update)."""
    place = place or region.current()
    market, currency = place["market"], place["currency"]
    if vault is None and server_prices.held():
        vault = _SITE_ONLY      # a sorter's Pi with no price file of its own yet: the site's prices
    if market == region.CANADA and vault and (found := vault.price(card, foil)):
        day = vault.price_date(card, foil) if hasattr(vault, "price_date") else ""
        if currency == "CAD":
            return found[0], found[1], day
        converted = region.convert(found[0], "CAD", currency)
        return (converted, found[1] + f", converted to {currency}", day) if converted is not None else (None, "", "")
    finishes = live.finishes(card.id) if live and hasattr(live, "finishes") else None
    today = live.prices(card.id) if live else None
    fetched = _day(live.priced_at(card.id)) if today and hasattr(live, "priced_at") else ""
    if market == region.CARDMARKET and today:
        eur, note = _pick(today, foil, finishes, "eur")
        if eur is not None:
            value = region.convert(eur, "EUR", currency)
            if value is not None:
                how = "Cardmarket price" + ("" if currency == "EUR" else f" × {exchange.rate('EUR', currency):.2f}")
                return value, how + (", " + note if note else ""), fetched
    usd, note, source, day = None, "", "", ""
    if today:
        usd, note = _pick(today, foil, finishes, "usd")
        source, day = "Scryfall today", fetched
    if usd is None:
        usd, note = _pick({"usd": card.price_usd, "usd_foil": card.price_usd_foil}, foil, finishes)
        source, day = "Scryfall", ""
    if usd is None:
        return None, "", ""
    if market == region.TCGPLAYER:
        source = "TCGplayer" + (" today" if source.endswith("today") else "")
    if currency == "CAD":
        rate = config.USD_TO_CAD
        return round(usd * rate, 2), f"{source} US price × {rate:.2f}{', ' + note if note else ''}", day
    value = region.convert(usd, "USD", currency)
    if value is None:
        return None, "", ""
    words = f"{source} US price" + ("" if currency == "USD" else f" × {exchange.rate('USD', currency):.2f}")
    return value, words + (", " + note if note else ""), day


def bin_for(card: Card, foil: bool, price: float | None, rules: dict | None = None, copy: int | None = None,
            live=None, owned: bool = False) -> tuple[int, str]:
    """Return (bin number, bin name) for a card whose price you already know. Pass the
    rules (sort_rules.load()) when doing many cards, so they're looked up once. `copy`:
    which copy of the card this is (for "copies beyond N"), if known. `owned`: it is
    in the collection already."""
    return sort_rules.pick(card, foil, price, rules, copy=copy, live=live, owned=owned)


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
