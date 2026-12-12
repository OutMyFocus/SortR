"""Today's US-to-Canadian dollar rate, from the Bank of Canada.

Only cards Commander Vault hasn't priced use this: their Scryfall USD price is
converted to CAD. The rate is saved in data/usd_cad.json and fetched again once a
day. With no internet it keeps the last saved rate, or config.USD_TO_CAD.
"""

import json
import time

import requests

from . import config

URL = "https://www.bankofcanada.ca/valet/observations/FXUSDCAD/json?recent=1"
CACHE = config.DATA_DIR / "usd_cad.json"


def _valid(saved) -> bool:
    """A saved rate that can be used: {"rate": a number above 0, "fetched": a time}."""
    return (isinstance(saved, dict) and isinstance(saved.get("rate"), (int, float)) and saved["rate"] > 0
            and isinstance(saved.get("fetched"), (int, float)))


def load_rate() -> tuple[float, str]:
    """Set config.USD_TO_CAD to the latest rate. Returns (rate, date of the rate).
    Called at start and then every hour (vault.Weekly.loop); it only asks the Bank of
    Canada when the saved rate is a day old."""
    try:
        saved = json.loads(CACHE.read_text())
    except (OSError, ValueError):
        saved = None
    if not _valid(saved):
        saved = None   # missing or damaged: fetch it again
    if saved and time.time() - saved["fetched"] < 24 * 3600:
        return _use(saved)
    try:
        obs = requests.get(URL, timeout=5, headers={"User-Agent": config.USER_AGENT}).json()["observations"][-1]
        fresh = {"rate": float(obs["FXUSDCAD"]["v"]), "date": str(obs["d"]), "fetched": time.time()}
        if not fresh["rate"] > 0:
            raise ValueError("no rate")
        saved = fresh
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved))
        tmp.replace(CACHE)
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, OSError):
        if saved is None:
            return config.USD_TO_CAD, ""
    return _use(saved)


def _use(saved: dict) -> tuple[float, str]:
    config.USD_TO_CAD = float(saved["rate"])
    return config.USD_TO_CAD, str(saved.get("date") or "")


# --- Other currencies (members outside Canada) ------------------------------------------------
#
# Each account can say where it is (region.py) and see its prices in its own money. The Bank of
# Canada publishes about 25 currencies against the Canadian dollar every business day; they are
# saved in data/fx_rates.json and fetched again once a day, like the US rate above.

ALL_URL = "https://www.bankofcanada.ca/valet/observations/group/FX_RATES_DAILY/json?recent=1"
ALL_CACHE = config.DATA_DIR / "fx_rates.json"
# Canadian dollars for one unit of each currency, used until the Bank of Canada has answered
# once (offline). Rough values from December 2026.
DEFAULT_CAD_PER = {
    "AUD": 0.94, "BRL": 0.25, "CHF": 1.67, "CNY": 0.215, "EUR": 1.55, "GBP": 1.86, "HKD": 0.18,
    "IDR": 0.000078, "INR": 0.0156, "JPY": 0.0089, "KRW": 0.00108, "MXN": 0.072, "MYR": 0.34,
    "NOK": 0.144, "NZD": 0.77, "PEN": 0.41, "PLN": 0.35, "SEK": 0.1375, "SGD": 1.11, "THB": 0.042,
    "TRY": 0.028, "TWD": 0.043, "ZAR": 0.082,
}
CAD_PER: dict[str, float] = dict(DEFAULT_CAD_PER)
_all_state = {"fetched": 0.0, "date": ""}


def load_all() -> dict[str, float]:
    """Fill CAD_PER with the latest Bank of Canada rates (asked once a day, saved in between)."""
    try:
        saved = json.loads(ALL_CACHE.read_text())
        if not (isinstance(saved, dict) and isinstance(saved.get("rates"), dict)
                and isinstance(saved.get("fetched"), (int, float))):
            saved = None
    except (OSError, ValueError):
        saved = None
    if saved is None or time.time() - saved["fetched"] >= 24 * 3600:
        try:
            js = requests.get(ALL_URL, timeout=8, headers={"User-Agent": config.USER_AGENT}).json()
            rates, date = {}, ""
            for obs in sorted(js["observations"], key=lambda o: str(o.get("d", ""))):
                for series, v in obs.items():
                    if series.startswith("FX") and series.endswith("CAD") and isinstance(v, dict):
                        try:
                            rate = float(v.get("v"))
                        except (TypeError, ValueError):
                            continue
                        if rate > 0:
                            rates[series[2:-3]] = rate
                            date = max(date, str(obs.get("d", "")))
            if not rates:
                raise ValueError("no rates")
            saved = {"rates": rates, "date": date, "fetched": time.time()}
            ALL_CACHE.parent.mkdir(parents=True, exist_ok=True)
            tmp = ALL_CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(saved))
            tmp.replace(ALL_CACHE)
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
            pass
    if saved:
        for cur, rate in saved["rates"].items():
            if isinstance(rate, (int, float)) and rate > 0 and cur not in ("USD", "CAD"):
                CAD_PER[str(cur)] = float(rate)
        _all_state.update(fetched=saved["fetched"], date=str(saved.get("date") or ""))
    return CAD_PER


def cad_per(currency: str) -> float | None:
    """Canadian dollars for one unit of `currency` (None for one the app doesn't know)."""
    currency = (currency or "").upper()
    if currency == "CAD":
        return 1.0
    if currency == "USD":
        return config.USD_TO_CAD
    return CAD_PER.get(currency)


def convert(amount: float | None, source: str, target: str) -> float | None:
    """`amount` of one currency in another, through the Canadian dollar. None if either
    currency has no rate."""
    if amount is None:
        return None
    if (source or "").upper() == (target or "").upper():
        return amount
    a, b = cad_per(source), cad_per(target)
    if not a or not b:
        return None
    return amount * a / b


def rate(source: str, target: str) -> float | None:
    """How many `target` for one `source`."""
    return convert(1.0, source, target)
