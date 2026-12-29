"""Finding one exact printing at a store (exact.py). The stores are faked from real listings."""

import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from mtgscanner import ca_prices, exact
from mtgscanner.exact import FAILED, Offer, Want


# --- Stores that answer like the real ones ----------------------------------------------------------

def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9★/']+", text.lower())


def _found(asked: list[str], there: list[str]) -> bool:
    """Shopify's search: every word has to be there, the last one only has to start a word."""
    return all(w in there for w in asked[:-1]) and any(t.startswith(asked[-1]) for t in there)


class Stores:
    """Shopify stores that answer the way the real ones do. A search looks in the titles
    (or in the SKUs, when asked to) and gives its best matches, what's in stock first:
    ten at the real stores, `best` here. A product's page is found by its address."""

    def __init__(self, best: int = 10, **catalogues):
        self.catalogues = {ca_prices.STORES[key][1]: products for key, products in catalogues.items()}
        self.best = best
        self.down, self.broken, self.calls = set(), set(), []   # stores not answering, pages not loading

    def shop(self, **kw) -> ca_prices.Shop:
        return ca_prices.Shop(get=self, **{"pause": 0, "tries": 1} | kw)

    def __call__(self, url: str):
        self.calls.append(url)
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self.catalogues or host in self.down:
            raise ConnectionError(url)
        products = self.catalogues[host]
        if parts.path == "/search/suggest.json":
            asked = parse_qs(parts.query)
            by_sku = asked.get("resources[options][fields]") == ["variants.sku"]
            hits = [p for p in products
                    if any(_found(_words(asked["q"][0]), _words(text))
                           for text in ([v["sku"] for v in p["variants"]] if by_sku else [p["title"]]))]
            hits.sort(key=lambda p: not any(v["available"] for v in p["variants"]))
            return {"resources": {"results": {"products": [
                {"title": p["title"], "handle": p["handle"], "vendor": p["vendor"]} for p in hits[:self.best]]}}}
        handle = parts.path.removeprefix("/products/").removesuffix(".js")
        if handle in self.broken:
            raise ConnectionError(url)
        for p in products:
            if p["handle"] == handle:
                return {"title": p["title"], "vendor": p["vendor"],
                        "variants": [v | {"price": round(v["price"] * 100)} for v in p["variants"]]}
        raise requests.HTTPError("404", response=SimpleNamespace(status_code=404, headers={}))


def item(title: str, *variants, handle: str | None = None, vendor: str = "") -> dict:
    """A product. Its variants are (title, SKU, price in dollars, in stock). Like Face to
    Face Games', its address is its title in lower case with dashes."""
    return {"title": title, "handle": handle or exact.slug(title), "vendor": vendor,
            "variants": [{"title": t, "sku": sku, "price": price, "available": stock} for t, sku, price, stock in variants]}


def find(stores: Stores, store: str, *want, **kw):
    return exact.find(stores.shop(), store, ca_prices.STORES[store][1], Want(*want, **kw))


def price(found) -> tuple | None:
    return (found.price, found.in_stock) if isinstance(found, Offer) else found


# --- Reading names, numbers, sets and SKUs --------------------------------------------------------

def test_face_to_face_titles_and_skus():
    assert exact.f2f_title("Krenko, Mob Boss [335] [Retro Frame] [Ravnica Remastered] [Foil]") == (
        "Krenko, Mob Boss", ["335"], "Ravnica Remastered", "foil")
    assert exact.f2f_title("Krenko, Mob Boss [138] [Magic 2013] [Non-Foil]") == ("Krenko, Mob Boss", ["138"], "Magic 2013", "")
    assert exact.f2f_title("Cryptothrall [155] [Universes Beyond: Warhammer 40,000] [Surge Foil]")[3] == "surge foil"
    assert exact.f2f_title("Mizzium Tank [WAR-138] [The List] [Non-Foil]")[1:3] == (["WAR-138"], "The List")
    assert exact.f2f_title("Sol Ring [Commander 2021]") == ("Sol Ring", [], "Commander 2021", None)   # an old listing
    assert exact.f2f_sku("SIN-MTG-SLD-2407-ENG-NM-F") == ("SLD", "2407", "ENG", "F")
    assert exact.f2f_sku("SIN-MTG-PLST-DDT-52-ENG-NM-NF") == ("PLST", "DDT-52", "ENG", "NF")
    assert exact.f2f_sku("SIN-MTG-NEO-1-JPN-NM-F")[2] == "JPN"
    assert exact.f2f_sku("M-M13-Krenko_Mo-138-NM-F") == ("M13", "138", "ENG", "F")
    assert exact.f2f_sku("MP-Siege-Ga-PDOM-143s-NM-F") == ("PDOM", "143s", "ENG", "F")
    assert exact.f2f_sku("4983622") is None and exact.f2f_sku(None) is None


def test_card_brawlers_skus():
    assert exact.cb_sku("MTG-M19-142-EN-NF-1") == ("M19", "142", [], "EN", "NF")
    assert exact.cb_sku("SLD-1494-GALAXY-EN-FO-2") == ("SLD", "1494", ["GALAXY"], "EN", "FO")
    assert exact.cb_sku("MTG-VOW-119//119-EN-FO-1") == ("VOW", "119", [], "EN", "FO")      # both faces of one card
    assert exact.cb_sku("MTG-LIST-WAR-137/264-EN-NF-1") == ("PLST", "WAR-137", [], "EN", "NF")   # The List
    assert exact.cb_sku("LIST-M19-142/280-EN-NF-1") == ("PLST", "M19-142", [], "EN", "NF")
    assert exact.cb_sku("MTG-NEO-1-JA-NF-1")[3] == "JA"
    assert exact.cb_sku("MTG-TRC-454-F-TQF4DHEBDI-1") is None     # its newer products: read from the title
    assert exact.cb_sku("MTG-XXX-12//13-EN-NF-1") is None and exact.cb_sku("") is None


def test_numbers_compare_without_leading_zeros_and_know_the_star():
    assert exact.number_key("0710") == "710" and exact.number_key("DDT-052") == "ddt-52"
    assert exact.number_key("100") == "100" and exact.number_key("0") == "0" and exact.number_key(None) == ""
    assert exact.number_match("0157", "157") == 2 and exact.number_match("143s", "143S") == 2
    assert exact.number_match("69x", "69★") == 2     # Face to Face Games writes the star as an x
    assert exact.number_match("69", "69★") == 1      # the star left out: maybe the card, maybe its neighbour
    assert exact.number_match("69★", "69") == 0 and exact.number_match("8", "80") == 0 and exact.number_match("", "8") == 0


def test_names_as_the_stores_write_them():
    assert exact.name_ok("Krenko, Mob Boss", "Krenko, Mob Boss") and exact.name_ok("Lim-Dûl's Vault", "Lim-Dul’s Vault")
    assert exact.name_ok("Fire", "Fire // Ice") and exact.name_ok("Fire // Ice", "Fire // Ice")
    assert exact.name_ok("Ajani Goldmane // Ajani Goldmane", "Ajani Goldmane")      # both sides of a two-sided card
    # A card printed under another name: that name first, or last after a slash at Hobbiesville.
    assert exact.name_ok("Makari the Lucky Grot - Krenko, Tin Street Kingpin", "Krenko, Tin Street Kingpin")
    assert exact.name_ok("Krenko, Tin Street Kingpin / Makari the Lucky Grot", "Krenko, Tin Street Kingpin")
    assert not exact.name_ok("Krenko, Tin Street Kingpin - Makari the Lucky Grot", "Krenko, Tin Street Kingpin")
    assert exact.name_ok("Krenko, Tin Street Kingpin - Makari the Lucky Grot", "Krenko, Tin Street Kingpin", flavor_last=True)
    assert not exact.name_ok("Krenko's Command", "Krenko, Mob Boss") and not exact.name_ok("Sol Ring Token", "Sol Ring")
    assert not exact.name_ok("Sheoldred // The True Scriptures - Serial Numbered", "Sheoldred // The True Scriptures")


def test_sets_compare_by_their_words():
    assert exact.same_set("Foundations: Promos", "Foundations Promos") and exact.same_set("MAGIC 2013", "Magic 2013")
    assert not exact.same_set("Ravnica", "Ravnica Remastered") and not exact.same_set("", "")
    # Next to a matching set code, one name inside the other is enough...
    assert exact.set_agrees("Secret Lair Drop Series", "Secret Lair Drop")
    assert exact.set_agrees("The Lord of the Rings: Tales of Middle-Earth Commander", "Tales of Middle-earth Commander")
    # ... unless the extra words mean another product.
    assert not exact.set_agrees("Dominaria Prerelease Promos", "Dominaria")
    assert not exact.set_agrees("Modern Horizons Art Series", "Modern Horizons")
    assert not exact.set_agrees("Secret Lair: From Cute to Brute", "Secret Lair Drop") and not exact.set_agrees("", "Dominaria")


def test_copies_that_are_not_the_plain_card():
    for title in ("Ajani Goldmane (745) (Autographed) [Secret Lair Drop Series]",
                  "Sheoldred // The True Scriptures - Serial Numbered [340] [Borderless] [March of the Machine] [Foil]",
                  "Sol Ring (Japanese) [Commander 2021]", "Sol Ring (Oversized) [Commander 2021]",
                  "Sol Ring [Commander 2021 Art Series]", "Sol Ring - Artist Proof"):
        assert exact.not_the_card(title, title.split(" (")[0].split(" [")[0].split(" - ")[0]), title
    # A word in the card's own name doesn't count.
    assert not exact.not_the_card("Signed in Blood [Magic 2011]", "Signed in Blood")
    assert not exact.not_the_card("Stampeding Rhino [43] [Magic 2010] [Foil]", "Stampeding Rhino")
    assert not exact.not_the_card("Altered Ego (Borderless) [SLD - 99]", "Altered Ego")
    assert exact.not_the_card("Signed in Blood (Signed by the artist) [Magic 2011]", "Signed in Blood")
    assert exact.near_mint("NM") and exact.near_mint("Near Mint Foil") and exact.near_mint("Near Mint / English / Foil")
    assert not exact.near_mint("Lightly Played") and not exact.near_mint("NM-Mint Japanese".replace("NM-Mint", "PL"))


def test_face_to_face_addresses_can_be_guessed():
    assert exact.slug("Nicol Bolas, Dragon-God [207] [War of the Spark] [Foil]") == "nicol-bolas-dragon-god-207-war-of-the-spark-foil"
    assert exact.slug("Urza's Saga") == "urzas-saga" and exact.slug("Lim-Dûl’s Vault") == "lim-duls-vault"
    assert exact.guesses("f2f", Want("Nicol Bolas, Dragon-God", "WAR", "207", True, "War of the Spark")) == [
        "nicol-bolas-dragon-god-207-war-of-the-spark-foil"]
    assert exact.guesses("f2f", Want("Coat of Arms", "8ED", "294★", False, "Eighth Edition")) == [
        "coat-of-arms-294x-eighth-edition-non-foil"]
    assert exact.guesses("f2f", Want("Sol Ring", "C21", "263")) == [] and exact.guesses("hob", Want("Sol Ring", "C21", "263", False, "Commander 2021")) == []
    assert exact.sibling("f2f", "sol-ring-263-commander-2021-non-foil", True) == "sol-ring-263-commander-2021-foil"
    assert exact.sibling("f2f", "sol-ring-263-commander-2021-foil", False) == "sol-ring-263-commander-2021-non-foil"
    assert exact.sibling("f2f", "sol-ring-263-commander-2021-non-foil", False) is None
    assert exact.sibling("f2f", "sol-ring-263-commander-2021-surge-foil", True) is None
    assert exact.sibling("hob", "sol-ring-c21-263", True) is None


# --- Which copy is the card's ----------------------------------------------------------------------

def offer(finish, price, in_stock=True, exact=True):  # noqa: A002
    return Offer(finish, price, in_stock, "", "", exact)


def test_the_finish_asked_for_is_the_one_chosen():
    plain, foil, surge, galaxy = offer("", 1.0), offer("foil", 5.0), offer("surge foil", 9.0), offer("galaxy foil", 20.0)
    regular, shiny = Want("Sol Ring", "SLD", "1"), Want("Sol Ring", "SLD", "1", True)
    assert exact.choose([plain, foil, surge], regular) is plain and exact.choose([foil, surge], regular) is None
    assert exact.choose([plain, foil, surge], shiny) is foil      # the plain foil, when there is one
    assert exact.choose([plain, surge], shiny) is surge           # the number's only foil is a special one
    assert exact.choose([surge, galaxy], shiny) is None           # two special foils: which one is it?
    assert exact.choose([plain], shiny) is None and exact.choose([], shiny) is None
    # The same product twice (two listings): the one in stock, then the cheapest.
    assert exact.choose([offer("", 2.0, False), offer("", 3.0), offer("", 4.0)], regular).price == 3.0
    assert exact.choose([offer("", 2.0, False), offer("", 3.0, False)], regular).price == 2.0


def test_a_number_with_a_star_is_only_matched_without_doubt():
    def star(foil, base):
        return Want("Coat of Arms", "8ED", "294★", foil, "Eighth Edition", base)
    plain, foil, surge = offer("", 1.0, exact=False), offer("foil", 5.0, exact=False), offer("surge foil", 9.0, exact=False)
    # A product with the star (Face to Face Games' 294x) is the card: nothing else is looked at.
    own = offer("foil", 7.0)
    assert exact.choose([own, foil, plain], star(True, ("nonfoil",))) is own
    assert exact.choose([own, plain], star(False, ("nonfoil",))) is None
    # The store left the star out. Not known what else has that number: no guess.
    assert exact.choose([foil], star(True, None)) is None
    # Tenth Edition: 294 is the non-foil, 294★ the foil. The number's foil is the star card...
    assert exact.choose([plain, foil], star(True, ("nonfoil",))) is foil
    assert exact.choose([plain, surge], star(True, ("nonfoil",))) is surge
    assert exact.choose([foil, surge], star(True, ("nonfoil",))) is None      # two foils under one number
    # ... and its non-foil is the other card, unless that card has no non-foil.
    assert exact.choose([plain], star(False, ("nonfoil",))) is None
    assert exact.choose([plain], star(False, ("foil",))) is plain and exact.choose([plain], star(False, ())) is plain
    # Warhammer: 155 comes in foil too, 155★ is the surge foil. Only a special foil next to
    # the plain one is surely the star card.
    assert exact.choose([foil, surge], star(True, ("nonfoil", "foil"))) is surge
    assert exact.choose([surge], star(True, ("nonfoil", "foil"))) is None
    assert exact.choose([foil], star(True, ("nonfoil", "foil"))) is None


# --- Face to Face Games ----------------------------------------------------------------------------

LTC = "Tales of Middle-earth Commander"       # Scryfall's name; the stores write it their own way


def f2f(title, sku, dollars, in_stock=True):
    return item(title, ("NM", sku, dollars, in_stock), ("PL", sku.replace("-NM-", "-PL-"), round(dollars * 0.8, 2), True))


def test_face_to_face_matches_name_number_set_and_finish():
    stores = Stores(f2f=[
        f2f("Saruman, the White Hand [8] [The Lord of the Rings: Tales of Middle-earth: Commander] [Non-Foil]",
            "SIN-MTG-LTC-8-ENG-NM-NF", 3.49),
        f2f("Saruman, the White Hand [8] [The Lord of the Rings: Tales of Middle-earth: Commander] [Foil]",
            "SIN-MTG-LTC-8-ENG-NM-F", 8.99, in_stock=False),
        f2f("Saruman, the White Hand [80] [The Lord of the Rings: Tales of Middle-earth: Commander] [Non-Foil]",
            "SIN-MTG-LTC-80-ENG-NM-NF", 0.25),
        f2f("Saruman, the White Hand [8] [Another Set] [Non-Foil]", "SIN-MTG-OTH-8-ENG-NM-NF", 0.50),
        f2f("Saruman of Many Colors [8] [The Lord of the Rings: Tales of Middle-earth: Commander] [Non-Foil]",
            "SIN-MTG-LTC-8-ENG-NM-NF", 0.75)])
    # The store's set name isn't Scryfall's: the set code in the SKU says it's the same set.
    assert price(find(stores, "f2f", "Saruman, the White Hand", "LTC", "8", False, LTC)) == (3.49, True)
    assert price(find(stores, "f2f", "Saruman, the White Hand", "LTC", "8", True, LTC)) == (8.99, False)   # sold out: still its price
    assert price(find(stores, "f2f", "Saruman, the White Hand", "LTC", "80", False, LTC)) == (0.25, True)
    # Another number, another set (same number), another card (same set and number): not listed.
    assert find(stores, "f2f", "Saruman, the White Hand", "LTC", "81", False, LTC) is None
    assert find(stores, "f2f", "Saruman, the White Hand", "LTR", "8", False, "The Lord of the Rings: Tales of Middle-earth") is None
    assert find(stores, "f2f", "Saruman, the White Hand", "", "", False, LTC) is None      # no printing to look for


def test_face_to_face_set_name_does_when_the_sku_has_another_code():
    stores = Stores(f2f=[f2f("Mizzium Tank [WAR-138] [The List] [Non-Foil]", "SIN-MTG-PLIST-686-ENG-NM-NF", 0.75),
                         f2f("Mizzium Tank [138] [War of the Spark] [Non-Foil]", "SIN-MTG-WAR-138-ENG-NM-NF", 0.35)])
    assert price(find(stores, "f2f", "Mizzium Tank", "PLST", "WAR-138", False, "The List")) == (0.75, True)
    assert price(find(stores, "f2f", "Mizzium Tank", "WAR", "138", False, "War of the Spark")) == (0.35, True)


def test_face_to_face_old_listings_without_a_number_use_the_sku():
    stores = Stores(f2f=[f2f("Krenko, Mob Boss [Magic 2013] [Foil]", "M-M13-Krenko_Mo-138-NM-F", 24.99),
                         f2f("Krenko, Mob Boss [Magic 2013] [Non-Foil]", "M-M13-Krenko_Mo-138-NM-NF", 4.99)])
    assert price(find(stores, "f2f", "Krenko, Mob Boss", "M13", "138", True, "Magic 2013")) == (24.99, True)
    assert price(find(stores, "f2f", "Krenko, Mob Boss", "M13", "138", False, "Magic 2013")) == (4.99, True)
    assert find(stores, "f2f", "Krenko, Mob Boss", "M13", "139", False, "Magic 2013") is None
    assert find(stores, "f2f", "Krenko, Mob Boss", "DDT", "138", False, "Duel Decks: Merfolk vs. Goblins") is None


def test_face_to_face_page_is_asked_for_by_its_address_first():
    stores = Stores(f2f=[f2f("Nicol Bolas, Dragon-God [207] [War of the Spark] [Foil]", "SIN-MTG-WAR-207-ENG-NM-F", 39.99, False)])
    assert price(find(stores, "f2f", "Nicol Bolas, Dragon-God", "WAR", "207", True, "War of the Spark")) == (39.99, False)
    assert stores.calls == [ca_prices.STORES["f2f"][1] + "/products/nicol-bolas-dragon-god-207-war-of-the-spark-foil.js"]


def test_face_to_face_sold_out_copy_is_found_behind_the_ones_in_stock():
    """Its search gives what's in stock first, and only its best matches."""
    stores = Stores(best=1, f2f=[
        f2f("Warren Instigator [0157] [Showcase] [Zendikar] [Secret Lair Drop] [Non-Foil]", "SIN-MTG-SLD-157-ENG-NM-NF", 6.99),
        f2f("Warren Instigator [0157] [Showcase] [Zendikar] [Secret Lair Drop] [Foil]", "SIN-MTG-SLD-157-ENG-NM-F", 12.99, False),
        f2f("Warren Instigator [154] [Zendikar] [Non-Foil]", "M-ZEN-Warren_In-154-NM-NF", 9.99),
        f2f("Warren Instigator [154] [Zendikar] [Foil]", "M-ZEN-Warren_In-154-NM-F", 44.99, False)])
    # By its whole SKU: the Secret Lair foil.
    assert price(find(stores, "f2f", "Warren Instigator", "SLD", "157", True, "Secret Lair Drop")) == (12.99, False)
    # By the page next to the non-foil's (...-non-foil and ...-foil): the Zendikar foil, whose SKU is an old one.
    stores.catalogues[ca_prices.STORES["f2f"][1]][3]["handle"] = "warren-instigator-154-zendikar-1-foil"
    stores.catalogues[ca_prices.STORES["f2f"][1]][2]["handle"] = "warren-instigator-154-zendikar-1-non-foil"
    assert price(find(stores, "f2f", "Warren Instigator", "ZEN", "154", True, "Zendikar")) == (44.99, False)


def test_face_to_face_special_foils():
    wh = "Universes Beyond: Warhammer 40,000"
    stores = Stores(f2f=[
        f2f(f"Cryptothrall [155] [{wh}] [Surge Foil]", "SIN-MTG-40K-155-ENG-NM-SF", 69.99),
        f2f(f"Cryptothrall [155] [{wh}] [Non-Foil]", "SIN-MTG-40K-155-ENG-NM-NF", 0.99),
        f2f("Ulamog, the Defiler [476] [Modern Horizons 3] [Etched Foil]", "SIN-MTG-MH3-476-ENG-NM-EF", 49.99),
        f2f("Counterspell [267] [Modern Horizons 2] [Foil]", "SIN-MTG-MH2-267-ENG-NM-F", 8.99),
        f2f("Counterspell [267] [Modern Horizons 2] [Etched Foil]", "SIN-MTG-MH2-267-ENG-NM-EF", 5.99),
        f2f("Sol Ring [1494] [Borderless] [Wormhole] [Secret Lair Drop] [Galaxy Foil]", "SIN-MTG-SLD-1494-ENG-NM-XF", 249.99),
        f2f("Sol Ring [1494] [Borderless] [Wormhole] [Secret Lair Drop] [Rainbow Foil]", "SIN-MTG-SLD-1494-ENG-NM-RF", 99.99)])
    commander = "Warhammer 40,000 Commander"
    # Scryfall's 155★ is the surge foil of 155, which only comes in non-foil.
    assert price(find(stores, "f2f", "Cryptothrall", "40K", "155★", True, commander, base_finishes=("nonfoil",))) == (69.99, True)
    assert find(stores, "f2f", "Cryptothrall", "40K", "155★", True, commander) is None         # not known what 155 is
    assert find(stores, "f2f", "Cryptothrall", "40K", "155★", False, commander, base_finishes=("nonfoil",)) is None
    assert price(find(stores, "f2f", "Cryptothrall", "40K", "155", False, commander)) == (0.99, True)
    # A printing whose only foil is an etched one.
    assert price(find(stores, "f2f", "Ulamog, the Defiler", "MH3", "476", True, "Modern Horizons 3")) == (49.99, True)
    assert find(stores, "f2f", "Ulamog, the Defiler", "MH3", "476", False, "Modern Horizons 3") is None
    # Foil and etched foil under one number: the foil, even when the etched one is cheaper.
    assert price(find(stores, "f2f", "Counterspell", "MH2", "267", True, "Modern Horizons 2")) == (8.99, True)
    # Two special foils and no plain one: can't tell which is meant.
    assert find(stores, "f2f", "Sol Ring", "SLD", "1494", True, "Secret Lair Drop") is None


def test_face_to_face_never_matches_serial_numbered_signed_or_foreign_copies():
    stores = Stores(f2f=[
        f2f("Sheoldred // The True Scriptures - Serial Numbered [340] [Borderless] [March of the Machine] [Foil]",
            "SIN-MTG-MOM-340-SERIALIZED-ENG-NM-F", 3999.99),
        f2f("Ajani Goldmane // Ajani Goldmane [0745] [Borderless] [Signed] [Magic: The Baseballing] [Secret Lair Drop] [Foil]",
            "SIN-MTG-SLD-745-ENG-NM-F", 299.99),
        f2f("Jin-Gitaxias, Progress Tyrant [59] [Kamigawa: Neon Dynasty] [Foil]", "SIN-MTG-NEO-59-JPN-NM-F", 99.99),
        f2f("Sol Ring [263] [Oversized] [Commander 2021] [Non-Foil]", "SIN-MTG-OC21-263-ENG-NM-NF", 2.99)])
    assert find(stores, "f2f", "Sheoldred // The True Scriptures", "MOM", "340", True, "March of the Machine") is None
    assert find(stores, "f2f", "Ajani Goldmane // Ajani Goldmane", "SLD", "745", True, "Secret Lair Drop") is None
    assert find(stores, "f2f", "Jin-Gitaxias, Progress Tyrant", "NEO", "59", True, "Kamigawa: Neon Dynasty") is None
    assert find(stores, "f2f", "Sol Ring", "C21", "263", False, "Commander 2021") is None


def test_a_title_and_a_sku_that_disagree_are_not_trusted():
    stores = Stores(f2f=[item("Sol Ring [263] [Commander 2021] [Non-Foil]", ("NM", "SIN-MTG-C21-263-ENG-NM-F", 12.0, True),
                              ("NM", "", 0, True), ("NM-Mint", "SIN-MTG-C21-263-ENG-NM-NF", 3.0, True),
                              ("PL", "SIN-MTG-C21-263-ENG-PL-NF", 1.0, True))])
    assert price(find(stores, "f2f", "Sol Ring", "C21", "263", False, "Commander 2021")) == (3.0, True)
    assert find(stores, "f2f", "Sol Ring", "C21", "263", True, "Commander 2021") is None


# --- When a store doesn't answer -------------------------------------------------------------------

def test_a_store_that_doesnt_answer_is_not_a_store_without_the_card():
    host = ca_prices.STORES["f2f"][1]
    listing = f2f("Sol Ring [263] [Borderless] [Commander 2021] [Non-Foil]", "SIN-MTG-C21-263-ENG-NM-NF", 3.99)
    stores = Stores(f2f=[listing])
    want = ("Sol Ring", "C21", "263", False, "Commander 2021")
    assert price(find(stores, "f2f", *want)) == (3.99, True)
    assert find(stores, "f2f", "Sol Ring", "C21", "264", False, "Commander 2021") is None      # it answered: not listed
    # The store is down: it's asked once, not once for every way of searching.
    stores.down.add(host)
    stores.calls.clear()
    assert find(stores, "f2f", *want) is FAILED and len(stores.calls) == 1
    # The store is up but the one page that could be the card doesn't load.
    stores.down.clear()
    stores.broken.add(listing["handle"])
    assert find(stores, "f2f", *want) is FAILED
    # No store at all for this key, or nothing to look for: not listed.
    assert exact.find(stores.shop(), "401", ca_prices.STORES["401"][1], Want(*want)) is None


def test_too_many_look_alikes_are_not_guessed_at(monkeypatch):
    monkeypatch.setattr(exact, "MAX_PAGES", 3)      # the guessed address, then two of the store's matches
    others = [item("Sol Ring [Commander 2021] [Non-Foil]", ("NM", f"M-{code}-Sol_Ring-263-NM-NF", 1.0 + i, True), handle=f"sr-{code}")
              for i, code in enumerate(("C19", "C20"))]
    mine = item("Sol Ring [Commander 2021] [Non-Foil]", ("NM", "M-C21-Sol_Ring-263-NM-NF", 3.0, True), handle="sr-c21")
    want = ("Sol Ring", "C21", "263", False, "Commander 2021")
    assert price(find(Stores(f2f=[others[0], mine, others[1]]), "f2f", *want)) == (3.0, True)
    assert find(Stores(f2f=others + [mine]), "f2f", *want) is FAILED      # two matches read, the third could be it


# --- Hobbiesville ----------------------------------------------------------------------------------

def test_hobbiesville_listings():
    stores = Stores(hob=[
        item("Krenko, Mob Boss (Retro Frame) (RVR-335)", ("NM", "MTG-RVR-335-517674-1", 5.75, False), ("LP", "MTG-RVR-335-517674-2", 4.89, True)),
        item("Krenko, Mob Boss (Retro Frame) (RVR-335) Foil", ("NM", "MTG-RVR-335-F-517674-1", 15.25, True)),
        item("Krenko, Mob Boss (LIST-DDT-52)", ("NM", "MTG-LIST-DDT-52-204716-1", 4.25, True)),
        item("Krenko, Mob Boss (DDT-52)", ("NM", "MTG-DDT-052-70012-1", 3.10, True)),
        item("Eternal Witness (5DN-086)", ("NM", "MTG-5DN-086-12345-1", 6.50, True)),
        item("Krenko, Tin Street Kingpin / Makari the Lucky Grot (SLD-1027) (Borderless)", ("NM", "MTG-SLD-1027-450591-1", 65.25, False)),
        item("Inspiring Refrain (Extended Art) (Surge Foil) (WHO-1061): (Extended Art) Foil", ("NM", "MTG-WHO-1061-F-519401-1", 1.50, False)),
        item("Ajani Goldmane (M11-1) (Japanese)", ("NM", "MTG-M11-001-JP-33-1", 9.0, True))])
    assert price(find(stores, "hob", "Krenko, Mob Boss", "RVR", "335", False, "Ravnica Remastered")) == (5.75, False)   # Near Mint only
    assert price(find(stores, "hob", "Krenko, Mob Boss", "RVR", "335", True, "Ravnica Remastered")) == (15.25, True)
    assert price(find(stores, "hob", "Krenko, Mob Boss", "PLST", "DDT-52", False, "The List")) == (4.25, True)
    assert price(find(stores, "hob", "Krenko, Mob Boss", "DDT", "52", False, "Duel Decks: Merfolk vs. Goblins")) == (3.10, True)
    assert price(find(stores, "hob", "Eternal Witness", "5DN", "86", False, "Fifth Dawn")) == (6.50, True)     # its SKU pads the number
    assert price(find(stores, "hob", "Krenko, Tin Street Kingpin", "SLD", "1027", False, "Secret Lair Drop")) == (65.25, False)
    assert price(find(stores, "hob", "Inspiring Refrain", "WHO", "1061", True, "Doctor Who")) == (1.50, False)
    assert find(stores, "hob", "Inspiring Refrain", "WHO", "1061", False, "Doctor Who") is None
    assert find(stores, "hob", "Krenko, Mob Boss", "RVR", "336", False, "Ravnica Remastered") is None
    assert find(stores, "hob", "Ajani Goldmane", "M11", "1", False, "Magic 2011") is None


# --- L'Univers de la Carte -------------------------------------------------------------------------

def test_univers_de_la_carte_listings():
    stores = Stores(udc=[
        item("Fire // Ice [MH2 - 290]", ("Near Mint / French / Normal", "1", 0.30, True),
             ("Near Mint / English / Normal", "2", 0.49, True), ("Lightly Played / English / Foil", "3", 1.00, True),
             ("Near Mint / English / Foil", "4", 2.00, False), vendor="Modern Horizons 2"),
        item("Fire // Ice [APC - 128]", ("Near Mint / English / Normal", "5", 1.99, True), vendor="Apocalypse"),
        item("Krenko, Tin Street Kingpin - Makari the Lucky Grot (Borderless) [SLD - 1027]",
             ("Near Mint / English / Normal", "6", 59.99, True), vendor="Secret Lair Drop"),
        item("Krenko, Mob Boss (Retro Frame) [RVR - 335]", ("Near Mint / English / Normal", "7", 4.50, True), vendor="Ravnica Remastered")])
    assert price(find(stores, "udc", "Fire // Ice", "MH2", "290", False, "Modern Horizons 2")) == (0.49, True)     # the English copy
    assert price(find(stores, "udc", "Fire // Ice", "MH2", "290", True, "Modern Horizons 2")) == (2.00, False)
    assert price(find(stores, "udc", "Fire // Ice", "APC", "128", False, "Apocalypse")) == (1.99, True)
    assert find(stores, "udc", "Fire // Ice", "APC", "128", True, "Apocalypse") is None
    assert price(find(stores, "udc", "Krenko, Tin Street Kingpin", "SLD", "1027", False, "Secret Lair Drop")) == (59.99, True)
    assert find(stores, "udc", "Krenko, Mob Boss", "RVR", "107", False, "Ravnica Remastered") is None


# --- Card Brawlers ---------------------------------------------------------------------------------

def cb(title, sku, dollars, in_stock=False, foil=False):
    kinds = ["Near Mint", "Lightly Played"] if not foil else ["Near Mint Foil", "Lightly Played Foil"]
    return item(title, *[(kind, f"{sku}-{i + 1}", round(dollars * (1 - i * 0.15), 2), in_stock) for i, kind in enumerate(kinds)])


def test_card_brawlers_number_is_in_the_sku():
    lotr = "The Lord of the Rings: Tales of Middle-Earth Commander"
    stores = Stores(cb=[
        cb(f"Saruman, the White Hand [{lotr}]", "LTC-8-EN-NF", 1.00),
        cb(f"Saruman, the White Hand (Extended Art) [{lotr}]", "LTC-91-EN-NF", 7.05, in_stock=True),
        item("Krenko, Mob Boss [Magic 2013]", ("Near Mint", "MTG-M13-138-EN-NF-1", 6.00, True),
             ("Near Mint Foil", "MTG-M13-138-EN-FO-1", 30.00, False), ("Lightly Played Foil", "MTG-M13-138-EN-FO-2", 25.00, True)),
        cb("Henrika Domnathi // Henrika, Infernal Seer [Innistrad: Crimson Vow]", "MTG-VOW-119//119-EN-NF", 2.50),
        cb("Krenko, Tin Street Kingpin [The List]", "MTG-LIST-WAR-137/264-EN-NF", 5.55),
        cb("Siege-Gang Commander [Dominaria Prerelease Promos]", "MTG-PDOM-143-EN-FO", 2.70, foil=True),
        cb("Siege-Gang Commander [Dominaria]", "MTG-DOM-143-EN-NF", 0.60),
        cb("Arcane Signet (1492) (Galaxy Foil) [Secret Lair Drop Series]", "SLD-1492-GALAXY-EN-FO", 135.95, foil=True),
        cb("Ajani Goldmane (745) (Autographed) [Secret Lair Drop Series]", "SLD-745-EN-FO", 2548.70, foil=True),
        cb("Sol Ring (Promo) [Commander 2021]", "MTG-C21-263-PROMO-EN-NF", 9.00),
        cb("Sol Ring [Commander 2021]", "MTG-C21-263-JA-NF", 8.00)])
    assert price(find(stores, "cb", "Saruman, the White Hand", "LTC", "8", False, LTC)) == (1.00, False)
    assert price(find(stores, "cb", "Saruman, the White Hand", "LTC", "91", False, LTC)) == (7.05, True)
    assert find(stores, "cb", "Saruman, the White Hand", "LTC", "8", True, LTC) is None
    assert price(find(stores, "cb", "Krenko, Mob Boss", "M13", "138", False, "Magic 2013")) == (6.00, True)
    assert price(find(stores, "cb", "Krenko, Mob Boss", "M13", "138", True, "Magic 2013")) == (30.00, False)     # the foil variant
    assert find(stores, "cb", "Krenko, Mob Boss", "M14", "138", False, "Magic 2014") is None
    assert price(find(stores, "cb", "Henrika Domnathi // Henrika, Infernal Seer", "VOW", "119", False, "Innistrad: Crimson Vow")) == (2.50, False)
    assert price(find(stores, "cb", "Krenko, Tin Street Kingpin", "PLST", "WAR-137", False, "The List")) == (5.55, False)
    # A prerelease card is Scryfall's 143s in "Dominaria Promos"; the set's own 143 is another card.
    assert price(find(stores, "cb", "Siege-Gang Commander", "PDOM", "143s", True, "Dominaria Promos")) == (2.70, False)
    assert price(find(stores, "cb", "Siege-Gang Commander", "DOM", "143", False, "Dominaria")) == (0.60, False)
    assert find(stores, "cb", "Siege-Gang Commander", "DOM", "143", True, "Dominaria") is None
    assert price(find(stores, "cb", "Arcane Signet", "SLD", "1492", True, "Secret Lair Drop")) == (135.95, False)
    # An autographed copy, a promo and a Japanese copy share the card's set and number.
    assert find(stores, "cb", "Ajani Goldmane // Ajani Goldmane", "SLD", "745", True, "Secret Lair Drop") is None
    assert find(stores, "cb", "Sol Ring", "C21", "263", False, "Commander 2021") is None


def test_card_brawlers_newer_products_name_the_printing_in_the_title():
    stores = Stores(cb=[
        item("Spell Pierce (SOA-023) - Secrets of Strixhaven", ("Near Mint", "MTG-SOA-023-AB12CD34EF-1", 0.50, True),
             ("Lightly Played", "MTG-SOA-023-AB12CD34EF-2", 0.40, True)),
        item("Spell Pierce (SOA-023) - Secrets of Strixhaven Foil", ("Near Mint", "MTG-SOA-023-F-ZZ12CD34EF-1", 1.75, False)),
        item("Shared Animosity (Surge Foil) (TRC-454) - Commander: Star Trek Foil", ("Near Mint", "MTG-TRC-454-F-TQF4DHEBDI-1", 3.95, False))])
    assert price(find(stores, "cb", "Spell Pierce", "SOA", "23", False, "Secrets of Strixhaven")) == (0.50, True)
    assert price(find(stores, "cb", "Spell Pierce", "SOA", "23", True, "Secrets of Strixhaven")) == (1.75, False)
    assert find(stores, "cb", "Spell Pierce", "ZEN", "23", False, "Zendikar") is None
    assert price(find(stores, "cb", "Shared Animosity", "TRC", "454", True, "Star Trek Commander")) == (3.95, False)
    assert find(stores, "cb", "Shared Animosity", "TRC", "454", False, "Star Trek Commander") is None


@pytest.mark.parametrize("store", ["f2f", "hob", "udc", "cb"])
def test_every_store_says_failed_when_it_is_down(store):
    stores = Stores(**{store: []})
    assert find(stores, store, "Sol Ring", "C21", "263", False, "Commander 2021") is None
    stores.down.add(ca_prices.STORES[store][1])
    assert find(stores, store, "Sol Ring", "C21", "263", False, "Commander 2021") is FAILED


# --- The Storefront API: one question brings the products and all their copies ----------------------

class Api:
    """The same stores behind Shopify's Storefront API. `answers` are given first, in order."""

    def __init__(self, stores: Stores, *answers):
        self.stores, self.answers, self.calls = stores, list(answers), []

    def shop(self, **kw) -> ca_prices.Shop:
        return ca_prices.Shop(get=self.stores, post=self, **{"pause": 0, "tries": 1} | kw)

    @staticmethod
    def node(p: dict, currency="CAD", more=False) -> dict:
        return {"title": p["title"], "handle": p["handle"], "vendor": p["vendor"], "variants": {
            "pageInfo": {"hasNextPage": more},
            "nodes": [{"title": v["title"], "sku": v["sku"], "availableForSale": v["available"],
                       "price": {"amount": str(v["price"]), "currencyCode": currency}} for v in p["variants"]]}}

    def __call__(self, url: str, body: dict):
        self.calls.append(body["variables"])
        if self.answers:
            a = self.answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        products = self.stores.catalogues[url.removesuffix(ca_prices.API_PATH)]
        if "h" in body["variables"]:
            hit = next((p for p in products if p["handle"] == body["variables"]["h"]), None)
            return {"data": {"product": hit and self.node(hit)}}
        words = _words(body["variables"]["q"])
        return {"data": {"search": {"nodes": [self.node(p) for p in products
                if any(_found(words, _words(t)) for t in [p["title"]] + [v["sku"] for v in p["variants"]])]}}}


def refusal(code: int, retry_after=None):
    headers = {} if retry_after is None else {"Retry-After": str(retry_after)}
    return requests.HTTPError(str(code), response=SimpleNamespace(status_code=code, headers=headers))


KRENKO = item("Krenko, Mob Boss [2407] [Borderless] [Goblin Storm] [Secret Lair Drop] [Foil]",
              ("NM", "SIN-MTG-SLD-2407-ENG-NM-F", 84.99, True), ("PL", "SIN-MTG-SLD-2407-ENG-PL-F", 76.49, False))
WANT = Want("Krenko, Mob Boss", "SLD", "2407", True, "Secret Lair Drop")
F2F = ca_prices.STORES["f2f"][1]


def test_the_api_prices_a_card_without_opening_product_pages():
    api = Api(Stores(f2f=[KRENKO]))
    got = exact.find(api.shop(), "f2f", F2F, WANT)
    assert price(got) == (84.99, True)
    assert len(api.calls) == 2 and api.stores.calls == []      # its likely address, then one search
    assert ca_prices.store_price(api.shop(), "f2f", "Krenko, Mob Boss") == [None, 0, 84.99]
    assert api.stores.calls == []


def test_only_canadian_dollars_count():
    answer = {"data": {"search": {"nodes": [Api.node(KRENKO, currency="USD")]}}}
    assert Api(Stores(f2f=[]), answer).shop().search(F2F, "Krenko")[0]["page"]["variants"] == []


def test_a_product_with_more_copies_than_fit_is_read_whole():
    api = Api(Stores(f2f=[KRENKO]), {"data": {"product": None}}, {"data": {"search": {"nodes": [Api.node(KRENKO, more=True)]}}})
    assert price(exact.find(api.shop(), "f2f", F2F, WANT)) == (84.99, True)
    assert api.calls[-1] == {"h": KRENKO["handle"]}


def test_a_store_without_the_api_is_asked_the_older_way():
    for no in (refusal(404), refusal(403), {"errors": [{"message": "no"}]}):
        api = Api(Stores(f2f=[KRENKO]), no)
        assert price(exact.find(api.shop(), "f2f", F2F, WANT)) == (84.99, True)
        assert len(api.calls) == 1 and api.stores.calls        # asked once, not for every card


def test_a_busy_api_is_not_given_up_on():
    api = Api(Stores(f2f=[KRENKO]), {"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]})
    shop = api.shop()
    assert exact.find(shop, "f2f", F2F, WANT) is FAILED
    assert price(exact.find(shop, "f2f", F2F, WANT)) == (84.99, True) and api.stores.calls == []


def test_too_many_requests_waits_and_never_skips_the_rest_of_the_list():
    busy = [refusal(429, 60)] * 3
    api = Api(Stores(f2f=[KRENKO]), *busy)
    shop, slept = api.shop(tries=3), []
    shop.sleep = slept.append
    assert exact.find(shop, "f2f", F2F, WANT) is FAILED         # still busy after three tries
    assert price(exact.find(shop, "f2f", F2F, WANT)) == (84.99, True)   # the next card waits its turn
    assert slept[:2] == [60, 60] and 55 < slept[2] <= 60
    # The scanner doesn't wait: it's told at once, and the store is left alone.
    api = Api(Stores(f2f=[KRENKO]), refusal(429, 60))
    shop = api.shop()
    assert exact.find(shop, "f2f", F2F, WANT) is FAILED and exact.find(shop, "f2f", F2F, WANT) is FAILED
    assert len(api.calls) == 1


def test_a_store_that_does_not_answer_keeps_its_last_name_price():
    api = Api(Stores(f2f=[KRENKO]), *[ConnectionError()] * 6)
    old = {"f2f": [5.0, 1, None]}
    assert ca_prices.card_prices(api.shop(), "Krenko, Mob Boss", old)["f2f"] == [5.0, 1, None]


def test_a_foil_only_printing_is_looked_up_as_the_foil():
    shop, key = Api(Stores(f2f=[KRENKO], cb=[], udc=[], hob=[])).shop(), "Krenko, Mob Boss|SLD|2407|0"
    assert ca_prices.printing_price(shop, key, "Secret Lair Drop") is None
    assert ca_prices.printing_price(shop, key, "Secret Lair Drop", None, ["foil"]) == [84.99, 1, "Face to Face Games"]
    assert ca_prices.made_foil(True, ["nonfoil"]) is False and ca_prices.made_foil(False, ["etched"]) is True
    assert ca_prices.made_foil(True, ["nonfoil", "foil"]) is True and ca_prices.made_foil(False, None) is False


# --- Cards that only exist in Japanese ------------------------------------------------------------

SWAMP_JP = item("Swamp - Japanese [298] [Full Art] [Kamigawa: Neon Dynasty] [Foil]",
                ("NM", "SIN-MTG-NEO-298-JPN-NM-F", 9.99, True), ("PL", "SIN-MTG-NEO-298-JPN-PL-F", 5.99, True))
SWAMP_EN = item("Swamp [288] [Kamigawa: Neon Dynasty] [Non-Foil]",
                ("NM", "SIN-MTG-NEO-288-ENG-NM-NF", 0.99, True))
ZOMBIFY_JP = item("Zombify - Japanese [101] [Borderless] [Secrets of Strixhaven: Mystical Archive] [Non-Foil]",
                  ("NM", "SIN-MTG-SOA-101-JPN-NM-NF", 0.49, False))
ZOMBIFY_EN = item("Zombify [36] [Showcase] [Secrets of Strixhaven: Mystical Archive] [Non-Foil]",
                  ("NM", "SIN-MTG-SOA-36-ENG-NM-NF", 0.59, True))


def test_a_card_only_printed_in_japanese_is_the_stores_japanese_product():
    api = Api(Stores(f2f=[SWAMP_JP, SWAMP_EN, ZOMBIFY_JP, ZOMBIFY_EN]))
    neo, soa = "Kamigawa: Neon Dynasty", "Secrets of Strixhaven: Mystical Archive"
    assert price(exact.find(api.shop(), "f2f", F2F, Want("Swamp", "NEO", "298", True, neo, japanese=True))) == (9.99, True)
    assert price(exact.find(api.shop(), "f2f", F2F, Want("Zombify", "SOA", "101", False, soa, japanese=True))) == (0.49, False)
    # A card that exists in English is never priced with a Japanese copy ...
    assert exact.find(api.shop(), "f2f", F2F, Want("Swamp", "NEO", "298", True, neo)) is None
    assert exact.find(api.shop(), "f2f", F2F, Want("Zombify", "SOA", "101", False, soa)) is None
    # ... and a Japanese-only card never with an English product, or the other finish.
    assert exact.find(api.shop(), "f2f", F2F, Want("Swamp", "NEO", "288", False, neo, japanese=True)) is None
    assert exact.find(api.shop(), "f2f", F2F, Want("Swamp", "NEO", "298", False, neo, japanese=True)) is None
    assert exact.find(api.shop(), "f2f", F2F, Want("Zombify", "SOA", "36", False, soa, japanese=True)) is None


def test_only_face_to_face_games_japanese_listings_are_read():
    hob = item("Swamp - Japanese (NEO-298) Foil", ("NM", "MTG-NEO-298-F-1", 7.0, True))
    for store, products in (("hob", [hob]), ("cb", [hob]), ("udc", [hob])):
        got = find(Stores(**{store: products}), store, "Swamp", "NEO", "298", True, "Kamigawa: Neon Dynasty", japanese=True)
        assert got is None


# --- Many products in one question, and what a store changed ----------------------------------------

class ManyApi(Api):
    """The Storefront API's answer to many products at once, and to "what changed last"."""

    def __init__(self, stores, *answers, changed=()):
        super().__init__(stores, *answers)
        self.changed = list(changed)

    def __call__(self, url: str, body: dict):
        v = body["variables"]
        if "h0" not in v and "c" not in v or self.answers:
            return super().__call__(url, body)
        self.calls.append(v)
        if "c" in v:
            at = int(v["c"] or 0)
            return {"data": {"products": {"pageInfo": {"hasNextPage": len(self.changed) > at + 2, "endCursor": str(at + 2)},
                                          "nodes": [{"handle": h, "updatedAt": t} for h, t in self.changed[at:at + 2]]}}}
        products = {p["handle"]: p for p in self.stores.catalogues[url.removesuffix(ca_prices.API_PATH)]}
        return {"data": {f"p{i}": products.get(v[f"h{i}"]) and self.node(products[v[f"h{i}"]], more=v[f"h{i}"] == "big")
                         for i in range(len(v))}}


def test_many_products_are_read_in_one_request():
    big = item("Big [1] [Set] [Non-Foil]", ("NM", "SIN-MTG-SET-1-ENG-NM-NF", 1.0, True), handle="big")
    api = ManyApi(Stores(f2f=[KRENKO, big]))
    got = api.shop().products(F2F, [KRENKO["handle"], "no-such-product", "big", KRENKO["handle"]])
    assert len(api.calls) == 1 and list(got) == [KRENKO["handle"], "no-such-product", "big"]
    assert got[KRENKO["handle"]]["variants"][0] == {"title": "NM", "sku": "SIN-MTG-SLD-2407-ENG-NM-F", "price": 84.99,
                                                    "available": True}
    assert got["no-such-product"] == {} and got["big"]["more"] and "more" not in got[KRENKO["handle"]]
    assert api.shop().products(F2F, []) == {} and len(api.calls) == 1
    # A store that doesn't answer, and one that finds the question too big: told apart.
    assert ManyApi(Stores(f2f=[]), ConnectionError("down")).shop().products(F2F, ["a"]) is None
    too_big = requests.HTTPError("429", response=SimpleNamespace(
        status_code=429, headers={}, text='{"errors":[{"message":"Complexity exceeded","extensions":{"code":"MAX_COMPLEXITY_EXCEEDED"}}]}'))
    shop = ManyApi(Stores(f2f=[KRENKO]), too_big).shop()
    assert shop.products(F2F, ["a", "b"]) is ca_prices.TOO_BIG
    assert price(exact.find(shop, "f2f", F2F, WANT)) == (84.99, True)      # (the store isn't taken for busy, or for gone)
    assert not shop.failed_at


def test_what_a_store_changed_last():
    api = ManyApi(Stores(f2f=[]), changed=[("c", "2026-12-29T17:30:10Z"), ("b", "2026-12-29T17:29:00Z"),
                                           ("a", "2026-12-29T17:00:00Z")])
    nodes, more = api.shop().changed(F2F)
    assert nodes == [("c", "2026-12-29T17:30:10Z"), ("b", "2026-12-29T17:29:00Z")] and more == "2"
    assert api.shop().changed(F2F, more) == ([("a", "2026-12-29T17:00:00Z")], None)
    assert ManyApi(Stores(f2f=[]), ConnectionError("down")).shop().changed(F2F) is None
    shop = ManyApi(Stores(f2f=[]), refusal(429, 30)).shop()
    assert shop.changed(F2F) is None and shop.failed_at      # busy: the watcher is told, and slows down
