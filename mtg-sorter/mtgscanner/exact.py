"""Finding one exact printing in a store's catalogue.

A card you own is one printing: a set, a collector number and a finish (foil or not).
The stores list every printing as its own product, so the right price for your card is
the price of that one product. This module reads what a store says about a product (its
title, its SKUs, its variants) and decides whether it is the printing asked for. When it
can't be sure the answer is "not listed": a missing price beats another printing's.

What each store shows (checked against a few hundred real listings):

  Face to Face Games      Krenko, Mob Boss [2407] [Borderless] [Goblin Storm] [Secret Lair Drop] [Foil]
                          SKU SIN-MTG-SLD-2407-ENG-NM-F (older ones: M-M13-Krenko_Mo-138-NM-F)
  Hobbiesville            Krenko, Mob Boss (SLD-2407) (Borderless) Foil
  L'Univers de la Carte   Krenko, Mob Boss (Borderless) [SLD - 2407], the set name as the vendor,
                          variants "Near Mint / English / Foil"
  Card Brawlers           Krenko, Mob Boss (SLD-2407) - Secret Lair Drop Series Foil, or
                          Krenko, Mob Boss [Magic 2013] with SKU MTG-M13-138-EN-NF-1

A product is the printing when it has the card's name, the card's collector number and
the card's set (the set code, or the set's full name). Then the finish has to be right
too, and only Near Mint English copies count.

Special foils. Stores print the kind of foil on the product (Surge Foil, Galaxy Foil,
Rainbow Foil...). Asked for a foil, the plain "Foil" product of that number is used; if
the store only has one special foil under that number, that one is the printing's foil.
Two different special foils and no plain one can't be told apart, so neither is used.

Cards that only exist in Japanese (the Mystical Archive's Japanese paintings, Kamigawa's
full-art lands). Face to Face Games writes "- Japanese" after the name and JPN in the
SKU: for such a printing, and only for one, that product is the card. A Japanese copy of
a card that also exists in English is never used.

Numbers with a star. Scryfall gives some cards their own number with a ★ (Tenth Edition
foils, Secret Lair rainbow foils, Warhammer surge foils); the stores mostly leave the
star out. Such a card is only matched when the store's products leave no doubt: see
choose().
"""

import re
import unicodedata
from dataclasses import dataclass

# The version of these matching rules. A printing's price saved under older rules might be
# another printing's, so it's thrown out and looked up again (ca_prices.printings_of).
# Raise it whenever the rules get stricter.
RULES = 3

FAILED = object()      # find(): the store didn't answer (not "the store doesn't list it")
MAX_PAGES = 6          # product pages read for one card at one store

# Copies that are not the plain English card: other languages, serial-numbered, signed and
# stamped copies, oversized and art cards. They share the card's set and number, so they
# are left out.
NOT_THE_CARD = re.compile(
    r"art series|art card|oversized|serial|misprint|signed|autograph|artist proof|stamp|\bdisplay|\btokens?\b|"
    r"playmat|sleeve|\bproxy\b|graded|altered|damaged|"
    r"japanese|\bjp\b|\bjpn\b|german|french|fran[cç]ais|italian|spanish|chinese|korean|russian|portuguese", re.I)
OTHER_LANGUAGE = re.compile(r"french|fran[cç]ais|japanese|german|italian|spanish|chinese|korean|russian|portuguese", re.I)


@dataclass(frozen=True)
class Want:
    """The printing to find."""
    name: str
    set_code: str
    number: str
    foil: bool = False
    set_name: str = ""
    # For a number with a ★ only: the finishes ("nonfoil", "foil", "etched") of the card with
    # the same number without the star, in the same set (Scryfall knows). () when there is
    # no such card, None when that isn't known: then a product numbered without the star
    # is not trusted.
    base_finishes: tuple | None = None
    # The printing only exists in Japanese (Scryfall says so), so the store's Japanese
    # product is this card, not a translation of it.
    japanese: bool = False


@dataclass(frozen=True)
class Offer:
    """A Near Mint English copy a store sells that is the printing asked for."""
    finish: str        # "" for non-foil, "foil", or a special foil's name ("surge foil")
    price: float
    in_stock: bool
    title: str
    handle: str
    exact: bool = True   # False when the store's number is the card's without its ★


# --- Comparing names, sets and numbers --------------------------------------------------

def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).lower().replace("’", "'")).strip()


def name_key(s: str) -> str:
    """A card name the way it compares: lower case, no accents, straight quotes."""
    s = unicodedata.normalize("NFKD", norm(s))
    return "".join(c for c in s if not unicodedata.combining(c))


def same_set(a: str, b: str) -> bool:
    """True when two spellings of a set name are the same set (Scryfall's and a store's):
    the same words, ignoring case and punctuation ("Foundations: Promos" = "Foundations
    Promos"). Strict on purpose: "Ravnica" is not "Ravnica Remastered"."""
    a, b = re.sub(r"[^a-z0-9]+", " ", norm(a)).strip(), re.sub(r"[^a-z0-9]+", " ", norm(b)).strip()
    return bool(a) and a == b


def set_agrees(store_name: str, set_name: str) -> bool:
    """A looser check, only ever used next to a matching set code: one name is inside the
    other ("Secret Lair Drop" in "Secret Lair Drop Series", "Adventures in the Forgotten
    Realms" in "Dungeons & Dragons: Adventures in the Forgotten Realms"), and the extra
    words are not the kind that mean another product (promos, tokens, art cards)."""
    a, b = (re.sub(r"[^a-z0-9]+", " ", norm(x)).split() for x in (store_name, set_name))
    if not a or not b:
        return False
    short, long = sorted((a, b), key=len)
    at = next((i for i in range(len(long) - len(short) + 1) if long[i:i + len(short)] == short), None)
    if at is None:
        return False
    extra = long[:at] + long[at + len(short):]
    return not any(w in ("promo", "promos", "prerelease", "tokens", "token", "art", "oversized", "minigames")
                   for w in extra)


def number_key(n) -> str:
    """A collector number the way it compares: 0710 = 710, DDT-052 = ddt-52."""
    return re.sub(r"(?<![0-9a-z])0+(?=\d)", "", str(n or "").strip().lower())


def number_match(shown, wanted) -> int:
    """2 when a store's number is the card's, 1 when it is the card's without its ★ (the
    stores mostly leave the star out), 0 when it's another number."""
    shown, wanted = number_key(shown), number_key(wanted)
    if not shown or not wanted:
        return 0
    if shown == wanted or ("★" in wanted and shown == wanted.replace("★", "x")):
        return 2   # (Face to Face Games writes the star as an x: [69x] is Eighth Edition's 69★)
    return 1 if "★" in wanted and shown == wanted.replace("★", "") else 0


def name_ok(shown: str, name: str, flavor_last: bool = False) -> bool:
    """True when a store's product name is this card. Stores write a double-faced card
    with one face or both, and a card printed under another name with that name first
    ("Makari the Lucky Grot - Krenko, Tin Street Kingpin"; Hobbiesville puts it last,
    after a slash). Anything else added to the name ("- Serial Numbered", "- Japanese")
    is another product."""
    shown, full = name_key(shown), name_key(name)
    front = full.split(" // ")[0]
    if shown in (full, front):
        return True
    if " // " in shown and " // " not in full and shown.split(" // ")[0] == front:
        return True
    for n in (full, front):
        if shown.endswith(" - " + n) or shown.startswith(n + " / "):
            return True
        if flavor_last and shown.startswith(n + " - "):
            return True
    return False


def not_the_card(title: str, name: str) -> bool:
    """True when a title says the product is not the plain English card (a signed copy, a
    Japanese one, an art card...). The card's own name is left out first: Signed in Blood
    and Stampeding Rhino are cards."""
    rest = name_key(title)
    for n in sorted({name_key(name), *name_key(name).split(" // ")}, key=len, reverse=True):
        rest = rest.replace(n, " ")
    return NOT_THE_CARD.search(rest) is not None


def near_mint(variant_title: str) -> bool:
    return re.match(r"^(nm|near mint)\b", str(variant_title).strip(), re.I) is not None


def _special_foil(title: str) -> str:
    """The special foil named in brackets in a title: "(Surge Foil)" -> "surge foil"."""
    found = re.findall(r"\(([^)]*\bfoil\b[^)]*)\)", title, re.I)
    return norm(found[0]) if found else ""


# --- Which copy is the card's ------------------------------------------------------------

def choose(offers: list[Offer], want: Want) -> Offer | None:
    """The offer that is this printing in this finish; the one in stock, then the cheapest,
    when a store lists it twice. None when the store's products leave a doubt."""
    if not offers:
        return None
    by_base = not any(o.exact for o in offers)    # the store leaves out the card's ★
    pool = offers if by_base else [o for o in offers if o.exact]
    plain = [o for o in pool if o.finish == ("foil" if want.foil else "")]
    special = [o for o in pool if o.finish not in ("", "foil")] if want.foil else []
    one_special = special if len({o.finish for o in special}) == 1 else []
    if not by_base:
        group = plain or one_special
    elif (base := want.base_finishes) is None:
        group = []                        # not known what else has this number: don't guess
    elif not want.foil:
        # The number without its ★ is another card, unless that card doesn't come in non-foil.
        group = [] if "nonfoil" in base else plain
    elif {"foil", "etched"} & set(base):
        group = one_special if plain else []   # the plain foil is the other card's, the special one the ★'s
    else:
        group = [] if plain and special else plain or one_special   # the number's only foil is the ★ card
    return min(group, key=lambda o: (not o.in_stock, o.price)) if group else None


# --- Face to Face Games -----------------------------------------------------------------

_F2F_JAPANESE = " - Japanese"
_F2F_NUMBER = re.compile(r"(?=[^\]]*\d)[A-Za-z0-9★†-]{1,10}")   # no spaces, at least one digit


def f2f_title(title: str) -> tuple[str, list[str], str, str | None]:
    """(name, collector numbers, set name, finish) in a Face to Face Games title:
    Krenko, Mob Boss [335] [Retro Frame] [Ravnica Remastered] [Foil] ->
    ("Krenko, Mob Boss", ["335"], "Ravnica Remastered", "foil"). The finish is "" for
    Non-Foil and None when the title doesn't say."""
    name, parts = title.split(" [")[0], re.findall(r"\[([^\]]+)\]", title)
    finish = None
    if parts and parts[-1].lower().endswith("foil"):
        finish = "" if parts[-1].lower() == "non-foil" else parts[-1].lower()
        parts = parts[:-1]
    numbers = [p for p in parts if _F2F_NUMBER.fullmatch(p)]
    words = [p for p in parts if p not in numbers]
    return name, numbers, words[-1] if words else "", finish


def f2f_sku(sku) -> tuple[str, str, str, str] | None:
    """(set code, collector number, language, finish code) in a Face to Face Games SKU:
    SIN-MTG-SLD-2407-ENG-NM-F, or the older M-M13-Krenko_Mo-138-NM-F and
    MP-Siege-Ga-PDOM-143s-NM-F (those are English)."""
    t = str(sku or "").split("-")
    if len(t) >= 7 and t[:2] == ["SIN", "MTG"]:
        return t[2].upper(), "-".join(t[3:-3]), t[-3].upper(), t[-1].upper()
    if len(t) >= 6 and t[0] == "M":
        return t[1].upper(), t[-3], "ENG", t[-1].upper()
    if len(t) >= 6 and t[0] == "MP":
        return t[-4].upper(), t[-3], "ENG", t[-1].upper()
    return None


def _f2f(want: Want, product: dict, variants: list[dict] | None) -> list[Offer] | bool:
    title = product.get("title", "")
    name, numbers, set_name, label = f2f_title(title)
    plain, language = title, "ENG"
    if want.japanese:      # Swamp - Japanese [298] [Full Art] [Kamigawa: Neon Dynasty] [Foil]
        if not name.endswith(_F2F_JAPANESE):
            return []
        name, language = name[:-len(_F2F_JAPANESE)], "JPN"
        plain = name + title[len(name) + len(_F2F_JAPANESE):]
    if not name_ok(name, want.name) or not_the_card(plain, want.name):
        return []
    match = max((number_match(n, want.number) for n in numbers), default=0)
    if numbers and not match:
        return []   # the title names another number
    if variants is None:
        return True
    skus = [f2f_sku(v.get("sku")) for v in variants]
    code = want.set_code.upper()
    if not numbers:   # no number in the title: the SKU's number has to do
        match = max((number_match(s[1], want.number) for s in skus if s and s[0] == code), default=0)
    if not match or not (same_set(set_name, want.set_name) or any(s and s[0] == code for s in skus)):
        return []
    out = []
    for v, sku in zip(variants, skus):
        if not near_mint(v.get("title", "")) or v["price"] <= 0 or (sku and sku[2] != language):
            continue
        if want.japanese and not sku:
            continue   # only the SKU says for sure which language the copy is
        finish = label
        if sku and label is not None and (sku[3] == "NF") != (label == ""):
            continue   # the title and the SKU disagree about the finish
        if finish is None:
            if not sku:
                continue
            finish = {"NF": "", "F": "foil"}.get(sku[3], sku[3].lower() + " foil")
        out.append(Offer(finish, v["price"], bool(v.get("available")), title, product.get("handle", ""), match == 2))
    return out


# --- Hobbiesville ------------------------------------------------------------------------

HOB_CODES = {"PLST": "LIST"}   # Hobbiesville's own code for The List


def _hob(want: Want, product: dict, variants: list[dict] | None) -> list[Offer] | bool:
    title = product.get("title", "")
    if want.japanese:
        return []      # (only Face to Face Games' way of listing these is known)
    if not name_ok(title.split(" (")[0], want.name) or not_the_card(title, want.name):
        return []
    code = HOB_CODES.get(want.set_code.upper(), want.set_code.upper())
    match = max((number_match(n, want.number) for c, n in re.findall(r"\(([A-Z0-9]{2,6})-([^)\s]+)\)", title)
                 if c == code), default=0)
    if not match:
        return []
    if variants is None:
        return True
    finish = ""
    if re.search(r"\bFoil\s*$", title) or _special_foil(title):
        finish = _special_foil(title) or ("etched foil" if re.search(r"Etched Foil\s*$", title) else "foil")
    return [Offer(finish, v["price"], bool(v.get("available")), title, product.get("handle", ""), match == 2)
            for v in variants if near_mint(v.get("title", "")) and v["price"] > 0]


# --- L'Univers de la Carte ---------------------------------------------------------------

def _udc(want: Want, product: dict, variants: list[dict] | None) -> list[Offer] | bool:
    title = product.get("title", "")
    if want.japanese:
        return []
    name = re.split(r" \(| \[", title)[0]
    m = re.search(r"\[([A-Z0-9-]{2,8}) - ([^\]]+)\]\s*$", title)
    if not m or not name_ok(name, want.name, flavor_last=True) or not_the_card(title, want.name):
        return []
    match = number_match(m.group(2), want.number)
    if not match or not (m.group(1) == want.set_code.upper() or same_set(product.get("vendor") or "", want.set_name)):
        return []
    if variants is None:
        return True
    out = []
    for v in variants:
        parts = [p.strip() for p in str(v.get("title", "")).split("/")]
        if not near_mint(parts[0]) or v["price"] <= 0 or OTHER_LANGUAGE.search(v.get("title", "")):
            continue
        finish = (_special_foil(title) or "foil") if "foil" in parts[-1].lower() else ""
        out.append(Offer(finish, v["price"], bool(v.get("available")), title, product.get("handle", ""), match == 2))
    return out


# --- Card Brawlers -----------------------------------------------------------------------

_CB_NEW = re.compile(r"\(([A-Z0-9]{2,6})-([0-9]+[a-z★]*)\)\s*-\s*(.+?)$")
# Words in a Card Brawlers SKU after the number that only describe the card's look...
_CB_LOOK = {"RETRO", "FRAME", "EXTENDED", "BORDERLESS", "SHOWCASE"}
# ... or its kind of foil. Any other word (PROMO, SERIALIZED, OVERSIZED) is another product.
_CB_FOILS = {"RAINBOW", "RF", "SURGE", "GALAXY", "RIPPLE", "CONFETTI", "HALO", "HF", "PFOIL", "ETCHED", "ETCH",
             "TEXTURED", "RAISED"}
_CB_LANGUAGES = {"EN", "JA", "JP", "FR", "DE", "IT", "ES", "PT", "RU", "KO", "ZHS", "ZHT", "CS", "CT"}


def cb_sku(sku) -> tuple[str, str, list[str], str, str] | None:
    """(set code, collector number, extra words, language, NF or FO) in a Card Brawlers SKU:
    MTG-M19-142-EN-NF-1, SLD-1618-RAINBOW-EN-FO-1, MTG-VOW-119//119-EN-FO-1 (both faces of
    a double-faced card), MTG-LIST-TSP-274/301-EN-NF-1 (The List: Scryfall's PLST TSP-274).
    None for its other kinds of SKU."""
    t = str(sku or "").upper().split("-")
    if t and t[0] == "MTG":
        t = t[1:]
    if len(t) >= 6 and t[0] == "LIST":
        t = ["PLST", f"{t[1]}-{t[2].split('/')[0]}"] + t[3:]
    if len(t) < 5 or t[-2] not in ("NF", "FO") or t[-3] not in _CB_LANGUAGES:
        return None
    number, _, back = t[1].partition("//")
    if (back and back != number) or not re.fullmatch(r"(?:[A-Z0-9]+-)?\d+[A-Z★]*", number):
        return None
    return t[0], number, t[2:-3], t[-3], t[-2]


def _cb(want: Want, product: dict, variants: list[dict] | None) -> list[Offer] | bool:
    title = product.get("title", "")
    if want.japanese:
        return []
    if not name_ok(re.split(r" \(| \[", title)[0], want.name, flavor_last=True) or not_the_card(title, want.name):
        return []
    code, handle = want.set_code.upper(), product.get("handle", "")
    if new := _CB_NEW.search(title):   # Spell Pierce (SOA-023) - Secrets of Strixhaven Foil
        match = number_match(new.group(2), want.number)
        if new.group(1) != code or not match:
            return []
        if variants is None:
            return True
        foil = new.group(3).endswith(" Foil") or bool(_special_foil(title))   # the whole product is foil, or not
        finish = (_special_foil(title) or "foil") if foil else ""
        return [Offer(finish, v["price"], bool(v.get("available")), title, handle, match == 2)
                for v in variants if near_mint(v.get("title", "")) and v["price"] > 0
                and (foil or "foil" not in str(v.get("title", "")).lower())]
    # Spell Pierce [Zendikar]: the title has no number, the SKU does (MTG-ZEN-67-EN-NF-1).
    m = re.search(r"\[([^\]]+)\]\s*$", title)
    if not m:
        return []
    shown_set, number = m.group(1), str(want.number)
    if number.lower().endswith("s") and re.search(r"\bprerelease\b", shown_set, re.I):
        # A prerelease card: Scryfall's PFDN 204s is [Foundations Prerelease Promos], MTG-PFDN-204-EN-FO-1.
        shown_set, number = re.sub(r"\s*\bprerelease\b", "", shown_set, flags=re.I), number[:-1]
    if not set_agrees(shown_set, want.set_name):
        return []
    shown = re.findall(r"\((\d+[a-z★]*)\)", title)     # some titles do carry it: Sol Ring (2315) (Rainbow Foil)
    if shown and not any(number_match(n, number) for n in shown):
        return []
    if variants is None:
        return True
    out = []
    for v in variants:
        sku = cb_sku(v.get("sku"))
        if not sku or not near_mint(v.get("title", "")) or v["price"] <= 0:
            continue
        match = number_match(sku[1], number)
        if sku[0] != code or not match or sku[3] != "EN" or any(w not in _CB_LOOK | _CB_FOILS for w in sku[2]):
            continue
        foil = "foil" in str(v.get("title", "")).lower()
        if foil != (sku[4] == "FO"):
            continue   # the variant and its SKU disagree about the finish
        special = _special_foil(title) or " ".join(w.lower() for w in sku[2] if w in _CB_FOILS)
        out.append(Offer((special or "foil") if foil else "", v["price"], bool(v.get("available")), title, handle,
                         match == 2))
    return out


# --- Asking a store ----------------------------------------------------------------------

READERS = {"f2f": _f2f, "hob": _hob, "udc": _udc, "cb": _cb}


def slug(text) -> str:
    """A title the way a Shopify store turns it into a product's address: lower case, no
    accents or apostrophes, and a dash for everything else."""
    text = unicodedata.normalize("NFKD", str(text).lower())
    text = "".join(c for c in text if not unicodedata.combining(c)).replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def guesses(store: str, want: Want) -> list[str]:
    """Product addresses worth trying before any search. Face to Face Games' addresses
    are its titles: Nicol Bolas, Dragon-God [207] [War of the Spark] [Foil] lives at
    nicol-bolas-dragon-god-207-war-of-the-spark-foil. Its search hides what's sold out
    behind its ten best matches, so asking for the page itself finds what a search can't."""
    if store != "f2f" or not want.set_name:
        return []
    finish = "foil" if want.foil else "non-foil"
    numbers = [want.number.replace("★", "x")] if "★" in want.number else [want.number]
    return [f"{slug(want.name)}-{slug(n)}-{slug(want.set_name)}-{finish}" for n in numbers]


def sibling(store: str, handle: str, foil: bool) -> str | None:
    """Where the other finish of a Face to Face Games product lives: ...-non-foil <-> ...-foil."""
    if store != "f2f":
        return None
    if foil and handle.endswith("-non-foil"):
        return handle[:-len("-non-foil")] + "-foil"
    if not foil and handle.endswith("-foil") and not handle.endswith("-non-foil"):
        return handle[:-len("-foil")] + "-non-foil"
    return None


def other_finish(store: str, title: str, foil: bool) -> bool:
    """True when a title says the product is the finish that wasn't asked for, at the
    stores that sell foil and non-foil as two products: its page needn't be read."""
    if store == "f2f":
        label = f2f_title(title)[3]
        return label is not None and (label == "") == foil
    if store == "hob" or (store == "cb" and _CB_NEW.search(title)):
        return bool(re.search(r"\bFoil\s*$", title) or _special_foil(title)) != foil
    return False


def searches(store: str, want: Want) -> list[tuple[str, str | None]]:
    """(search words, fields to search) to try at a store, best first. A store's search
    only gives its ten best matches, so a card with many printings is asked for by its
    number or its SKU as well as by name. A whole SKU finds a product even when it's
    sold out, which a search by name leaves for last."""
    front, code = want.name.split(" // ")[0], want.set_code.upper()
    number = str(want.number).strip().replace("★", "")
    if not code:           # only the set's name is known: the SKUs can't be asked for
        return [(f"{front} {number}", None), (front, None)] if store == "f2f" else [(front, None)]
    if store == "f2f":
        return [(f"{front} {number}", None),
                (f"SIN-MTG-{code}-{number}-{'JPN' if want.japanese else 'ENG'}-NM-{'F' if want.foil else 'NF'}", "variants.sku"),
                (f"SIN-MTG-{code}-{number}", "variants.sku"), (front, None)]
    if store == "hob":     # its SKUs: MTG-EMA-119-F-118715-1, MTG-SLD-017-..., MTG-LIST-DDT-52-...
        code = HOB_CODES.get(code, code)
        return [(f"MTG-{code}-{number.zfill(3) if number.isdigit() else number}", "variants.sku"),
                (f"{front} {code}-{number}", None), (front, None)]
    if store == "udc":
        return [(f"{front} {code}", None), (front, None)]
    if store == "cb":
        return [(f"MTG-{code}-{number}", "variants.sku"), (f"{front} {want.set_name or code}", None), (front, None)]
    return [(front, None)]


def on_page(store: str, want: Want, handle: str, page: dict) -> Offer | None:
    """The copy of this printing on one product's page (as Shop.page gives it), when that
    product alone settles it: None when the page isn't this printing in this finish, or
    leaves a doubt that only a look at the store's other products can clear (choose)."""
    reader = READERS.get(store)
    if not reader or not page or not page.get("variants"):
        return None
    product = {"title": page.get("title", ""), "handle": handle, "vendor": page.get("vendor")}
    return choose(reader(want, product, page["variants"]) or [], want)


def find(shop, store: str, host: str, want: Want):
    """The Near Mint price of this exact printing at one store: an Offer, None when the
    store doesn't list that printing, or FAILED when the store (or a product page that
    could be it) didn't answer."""
    reader = READERS.get(store)
    if not reader or not (want.name and want.number and (want.set_code or want.set_name)):
        return None
    seen, offers = set(), []
    state = {"pages": 0, "unread": False}

    def read(handle: str, product: dict | None = None) -> bool:
        """Read one product and keep its copies of this printing. False if it didn't load.
        A search that already brought the product's copies saves reading its page."""
        seen.add(handle)
        page = (product or {}).get("page")
        if not page:
            state["pages"] += 1
            page = shop.page(host, handle)
        if not page:
            state["unread"] |= page is None   # (an empty page: the store has no such product)
            return False
        product = (product or {"title": page.get("title", "")}) | {"handle": handle}
        got = reader(want, product | {"vendor": product.get("vendor") or page.get("vendor")}, page["variants"])
        offers.extend(got or [])
        return True

    def sure(best) -> bool:
        # A plain copy under the card's own number is the answer. A special foil, or a
        # number without its star, is only sure once every search has shown what else
        # the store has under that number.
        return bool(best) and best.exact and best.finish in ("", "foil")

    for handle in guesses(store, want):
        if read(handle) and sure(best := choose(offers, want)):
            return best
        if state["unread"]:
            return FAILED            # the store isn't answering: it isn't asked five more times
    for words, fields in searches(store, want):
        found = shop.search(host, words, fields)
        if found is None:
            return FAILED            # (this search might have been the one to find it)
        others = []
        for p in found:
            handle, title = p.get("handle"), p.get("title", "")
            if not handle or handle in seen or reader(want, p, None) is not True:
                continue
            if other_finish(store, title, want.foil):
                seen.add(handle)
                others.append(handle)    # not this finish, but this finish may live one step away
            elif state["pages"] >= MAX_PAGES and not p.get("page"):
                state["unread"] = True   # too many look-alikes to read them all: don't guess
            else:
                read(handle, p)
        if sure(best := choose(offers, want)):
            return best
        for handle in [h for h in (sibling(store, o, want.foil) for o in others) if h and h not in seen]:
            if state["pages"] < MAX_PAGES and read(handle) and sure(best := choose(offers, want)):
                return best
    if best := choose(offers, want):
        return best
    return FAILED if state["unread"] else None
