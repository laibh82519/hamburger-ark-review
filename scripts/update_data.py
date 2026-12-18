#!/usr/bin/env python3
"""Build the public hamburger-ark percentage snapshot.

Dollar amounts, costs, and market values may exist only as local variables
while a broker CSV is parsed. Published files keep percentages, ratios,
ranks, K9, and share counts. A missing service-account secret exits 0 and
leaves public/data untouched.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import logging
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ark_review

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "public" / "data"
LATEST_PATH = DATA_DIR / "latest.json"
HISTORY_DIR = DATA_DIR / "history"
SUMMARY_PATH = DATA_DIR / "nova-summary.txt"
SYMBOL_MAP_PATH = Path(__file__).resolve().parent / "tw_symbol_map.json"

DEFAULT_TW_FILE_ID = "1RC2b7ilf17mItHpeTcMVp6C3emJTAx2z"
DEFAULT_US_FILE_ID = "1HC6aNX85uyAPLZGuueHn5zp7eWWIxbz_"
DEFAULT_FOLDER_ID = "1wTHr5ai6CKqHBZb-7K_8hzoFcEvDrBQJ"
TW_CSV_FILENAME = "台股原始庫存.csv"
US_CSV_FILENAME = "美股原始庫存.csv"
FOLDER_LOOKUP_OFF = {"-", "none", "off"}

TAIPEI = timezone(timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (compatible; hamburger-ark-review/1.0; "
    "+https://github.com/laibh82519/hamburger-ark-review)"
)
K9_PERIOD = 9
K9_OVERSOLD = 20.0
K9_OVERBOUGHT = 80.0
WEIGHT_SHIFT_PP = 0.3
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
SPREADSHEET_MIME = "application/vnd.google-apps.spreadsheet"

LEAK_MARKERS = (
    "$",
    "NT$",
    "US$",
    "付出成本",
    "庫存成本",
    "成交均價",
    "預估損益",
    "總損益",
    "投資損益",
    "現值",
    "市價",
    "最新價",
    "可用庫存",
    "目前庫存",
    "cost_twd",
    "pnl_twd",
    "value_twd",
    "market_value",
    "avg_price",
)

TOTAL_PREFIXES = ("合計", "總計", "小計", "總和", "總資產", "總覽")
FILE_ID_RE = re.compile(r"[A-Za-z0-9_-]{10,128}")
TICKER_RE = re.compile(r"[A-Za-z0-9./-]{1,12}")


class UpdateError(Exception):
    """A safe, amount-free reason to skip writing."""


class LeakError(Exception):
    """Refused to write a document that is not percentage-only."""


class _Raw:
    """In-memory lot. ``repr`` deliberately omits amounts."""

    def __init__(
        self,
        market: str,
        symbol: str,
        name: str,
        cost_twd: float,
        value_twd: float,
        pnl_twd: float,
        shares: float | None = None,
        unrealized_pnl: float | None = None,
        currency: str | None = None,
    ):
        self.market = market
        self.symbol = symbol
        self.name = name
        self.cost_twd = cost_twd
        self.value_twd = value_twd
        self.pnl_twd = pnl_twd
        self.shares = shares
        self.unrealized_pnl = unrealized_pnl
        self.currency = currency

    def __repr__(self) -> str:
        return f"_Raw({self.market},{self.symbol},{self.name})"


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def clean_text(value: object) -> str:
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip()


def normalize_name(name: str) -> str:
    return clean_text(name).replace("臺", "台").replace(" ", "")


def is_total_label(text: str) -> bool:
    compact = re.sub(r"\s+", "", text or "")
    return compact.startswith(TOTAL_PREFIXES)


def parse_number(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()
    if text == "":
        return None
    text = text.replace("，", "").replace(",", "").replace(" ", "")
    text = text.replace("NT$", "").replace("US$", "").replace("$", "").replace("＄", "")
    text = text.replace("％", "%")
    if text.endswith("%"):
        text = text[:-1]
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    if text in {"", "-", "—", "–", "N/A", "n/a", "null", "None"}:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number):
        return None
    return number


def quantize(value: float | None, places: int | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    if places is None:
        return number
    return round(number, places)


def load_symbol_map_from(raw: dict) -> dict[str, str]:
    mapped: dict[str, str] = {}
    for name, symbol in raw.items():
        ticker = clean_text(symbol)
        if ticker:
            mapped[normalize_name(str(name))] = ticker
    return mapped


def load_symbol_map(path: Path = SYMBOL_MAP_PATH) -> dict[str, str]:
    if not path.exists():
        return {}
    return load_symbol_map_from(json.loads(path.read_text(encoding="utf-8")))


def resolve_tw_symbol(name: str, symbol_map: dict[str, str]) -> str:
    target = normalize_name(name)
    if target in symbol_map:
        return symbol_map[target]
    for key, symbol in symbol_map.items():
        if normalize_name(str(key)) == target:
            return str(symbol).strip()
    return ""


def read_csv_rows(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise UpdateError("CSV has no header row")
    fieldnames = [clean_text(name) for name in reader.fieldnames]
    rows: list[dict[str, str]] = []
    for raw in reader:
        row = {
            clean_text(key): "" if value is None else str(value).strip()
            for key, value in raw.items()
            if key is not None
        }
        rows.append(row)
    return fieldnames, rows


SHARE_COLUMNS = ("股數", "庫存股數", "持有股數", "目前庫存", "可用庫存", "Quantity", "Qty", "Shares", "shares")


def read_shares(row: dict) -> float | None:
    for name in SHARE_COLUMNS:
        if name not in row:
            continue
        number = parse_number(row.get(name))
        if number is None:
            continue
        if number < 0:
            return None
        return number
    return None


def _require_columns(fieldnames: list[str], required: tuple[str, ...], label: str) -> None:
    missing = [name for name in required if name not in fieldnames]
    if missing:
        raise UpdateError(f"{label} CSV is missing expected columns")


def _complete_amounts(cost: float | None, value: float | None, pnl: float | None) -> tuple[float, float, float] | None:
    if pnl is None and cost is not None and value is not None:
        pnl = value - cost
    if value is None and cost is not None and pnl is not None:
        value = cost + pnl
    if cost is None and value is not None and pnl is not None:
        cost = value - pnl
    if cost is None or value is None or pnl is None:
        return None
    if cost == 0 or not math.isfinite(cost) or not math.isfinite(value) or not math.isfinite(pnl):
        return None
    return cost, value, pnl


def to_twd(amount: float, currency: str, market: str, fx: float) -> float:
    code = clean_text(currency).upper().replace(" ", "")
    if code in {"TWD", "NTD", "台幣", "新台幣", "新臺幣"} or (code == "" and market == "TW"):
        return amount
    if code in {"USD", "US$", "美金", "美元"} or (code == "" and market == "US"):
        return amount * fx
    raise UpdateError("Unsupported currency label")


def parse_tw_csv(text: str, symbol_map: dict[str, str], fx: float) -> list[_Raw]:
    fieldnames, rows = read_csv_rows(text)
    _require_columns(fieldnames, ("股票名稱", "交易別", "付出成本", "現值"), "TW")
    parsed: list[_Raw] = []
    for row in rows:
        name = clean_text(row.get("股票名稱"))
        trade = clean_text(row.get("交易別"))
        if not name or is_total_label(name) or not trade:
            continue
        if len(name) > 80:
            logging.info("Skipping a TW row whose name is unexpectedly long")
            continue
        pnl = parse_number(row.get("預估損益"))
        if pnl is None:
            pnl = parse_number(row.get("總損益"))
        amounts = _complete_amounts(parse_number(row.get("付出成本")), parse_number(row.get("現值")), pnl)
        if amounts is None:
            logging.info("Skipping TW row with incomplete inputs: %s", name)
            continue
        cost, value, pnl_value = amounts
        try:
            cost_twd = to_twd(cost, row.get("幣別", ""), "TW", fx)
            value_twd = to_twd(value, row.get("幣別", ""), "TW", fx)
            pnl_twd = to_twd(pnl_value, row.get("幣別", ""), "TW", fx)
        except UpdateError:
            logging.info("Skipping TW row with an unsupported currency: %s", name)
            continue
        symbol = resolve_tw_symbol(name, symbol_map)
        if not symbol:
            logging.info("TW name is not in the symbol map yet: %s", name)
        parsed.append(_Raw(
            "TW", symbol, name, cost_twd, value_twd, pnl_twd,
            read_shares(row), pnl_twd, "TWD",
        ))
    return parsed


def parse_us_csv(text: str, fx: float) -> list[_Raw]:
    fieldnames, rows = read_csv_rows(text)
    _require_columns(fieldnames, ("代號", "股票名稱", "投資損益", "庫存成本", "現值"), "US")
    parsed: list[_Raw] = []
    for row in rows:
        symbol = clean_text(row.get("代號")).upper()
        name = clean_text(row.get("股票名稱")) or symbol
        if not symbol or is_total_label(symbol) or is_total_label(name):
            continue
        if not TICKER_RE.fullmatch(symbol) or len(name) > 80:
            continue
        amounts = _complete_amounts(
            parse_number(row.get("庫存成本")),
            parse_number(row.get("現值")),
            parse_number(row.get("投資損益")),
        )
        if amounts is None:
            logging.info("Skipping US row with incomplete inputs: %s", symbol)
            continue
        cost, value, pnl_value = amounts
        try:
            cost_twd = to_twd(cost, row.get("幣別", ""), "US", fx)
            value_twd = to_twd(value, row.get("幣別", ""), "US", fx)
            pnl_twd = to_twd(pnl_value, row.get("幣別", ""), "US", fx)
        except UpdateError:
            logging.info("Skipping US row with an unsupported currency: %s", symbol)
            continue
        parsed.append(_Raw(
            "US", symbol, name, cost_twd, value_twd, pnl_twd,
            read_shares(row), pnl_value, "USD",
        ))
    return parsed


def holding_key(holding: dict) -> str:
    symbol = clean_text(holding.get("symbol")).upper()
    market = clean_text(holding.get("market")).upper()
    if symbol:
        return f"{market}:{symbol}"
    return f"{market}:{normalize_name(holding.get('name') or '')}"


def merge_raws(raws: list[_Raw]) -> list[_Raw]:
    merged: dict[str, _Raw] = {}
    order: list[str] = []
    for raw in raws:
        key = holding_key({"market": raw.market, "symbol": raw.symbol, "name": raw.name})
        current = merged.get(key)
        if current is None:
            merged[key] = raw
            order.append(key)
            continue
        current.cost_twd += raw.cost_twd
        current.value_twd += raw.value_twd
        current.pnl_twd += raw.pnl_twd
        if current.shares is None and raw.shares is None:
            current.shares = None
        else:
            current.shares = (current.shares or 0) + (raw.shares or 0)
        if current.unrealized_pnl is None and raw.unrealized_pnl is None:
            current.unrealized_pnl = None
        else:
            current.unrealized_pnl = (current.unrealized_pnl or 0) + (raw.unrealized_pnl or 0)
        if not current.currency:
            current.currency = raw.currency
        if not current.symbol and raw.symbol:
            current.symbol = raw.symbol
    return [merged[key] for key in order]


def percentages_from_raws(raws: list[_Raw], places: int | None = 6) -> tuple[list[dict], float, dict[str, float]]:
    if not raws:
        raise UpdateError("No holdings were parsed")
    total_cost = sum(item.cost_twd for item in raws)
    total_value = sum(item.value_twd for item in raws)
    total_pnl = sum(item.pnl_twd for item in raws)
    if total_cost <= 0 or total_value <= 0:
        raise UpdateError("Parsed holdings have no positive base for percentages")
    holdings: list[dict] = []
    for item in raws:
        holdings.append(
            {
                "market": item.market,
                "symbol": item.symbol,
                "name": item.name,
                "weight_pct": quantize(item.value_twd / total_value * 100, places),
                "unrealized_return_pct": quantize(item.pnl_twd / item.cost_twd * 100, places),
                "contribution_pct": quantize(item.pnl_twd / total_cost * 100, places),
                "k9": None,
                "shares": ark_review._public_shares(item.shares),
                "unrealized_pnl": None if item.unrealized_pnl is None else float(item.unrealized_pnl),
                "currency": item.currency if item.currency in {"TWD", "USD"} else None,
            }
        )
    portfolio_return = quantize(total_pnl / total_cost * 100, places)
    weights = {
        "TW": quantize(sum(item.value_twd for item in raws if item.market == "TW") / total_value * 100, places) or 0.0,
        "US": quantize(sum(item.value_twd for item in raws if item.market == "US") / total_value * 100, places) or 0.0,
    }
    assert portfolio_return is not None
    return holdings, portfolio_return, weights


def yahoo_candidates(market: str, symbol: str) -> list[str]:
    ticker = clean_text(symbol)
    if not ticker:
        return []
    if market == "US":
        return [ticker.replace("/", "-")]
    return [f"{ticker}.TW", f"{ticker}.TWO"]


def stochastic_k(highs: list, lows: list, closes: list, period: int = K9_PERIOD) -> float | None:
    bars: list[tuple[float, float, float]] = []
    for high, low, close in zip(highs, lows, closes):
        if high is None or low is None or close is None:
            continue
        try:
            high_f, low_f, close_f = float(high), float(low), float(close)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(high_f) and math.isfinite(low_f) and math.isfinite(close_f)):
            continue
        bars.append((high_f, low_f, close_f))
    if len(bars) < period:
        return None
    window = bars[-period:]
    highest = max(bar[0] for bar in window)
    lowest = min(bar[1] for bar in window)
    close = window[-1][2]
    if highest == lowest:
        return None
    return (close - lowest) / (highest - lowest) * 100


def k9_from_chart(payload: dict) -> float | None:
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return None
    quotes = ((results[0].get("indicators") or {}).get("quote") or [])
    if not quotes:
        return None
    quote = quotes[0] or {}
    return stochastic_k(quote.get("high") or [], quote.get("low") or [], quote.get("close") or [])


def http_get_bytes(url: str, timeout: float = 8, opener=None) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json,text/plain,*/*"},
    )
    open_fn = opener or urllib.request.urlopen
    with open_fn(request, timeout=timeout) as response:
        return response.read()


def fetch_k9_value(market: str, symbol: str, opener=None, timeout: float = 8) -> float | None:
    for candidate in yahoo_candidates(market, symbol):
        url = (
            "https://query1.finance.yahoo.com/v8/finance/chart/"
            f"{urllib.parse.quote(candidate)}?range=3mo&interval=1d&includePrePost=false"
        )
        try:
            payload = json.loads(http_get_bytes(url, timeout=timeout, opener=opener).decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
            continue
        k9 = k9_from_chart(payload)
        if k9 is not None and math.isfinite(k9):
            return min(100.0, max(0.0, k9))
    return None


def attach_k9(holdings: list[dict], previous: dict | None, fetcher=None, places: int | None = 4) -> None:
    previous_k9 = {}
    for holding in (previous or {}).get("holdings") or []:
        if isinstance(holding, dict):
            previous_k9[holding_key(holding)] = holding.get("k9")

    def resolve(holding: dict) -> None:
        value = None
        if fetcher is not None and holding.get("symbol"):
            try:
                value = fetcher(holding.get("market") or "", holding.get("symbol") or "")
            except Exception:
                logging.info("K9 lookup failed for %s", holding.get("symbol") or holding.get("name"))
                value = None
        if value is None:
            value = previous_k9.get(holding_key(holding))
        if value is None:
            holding["k9"] = None
            return
        try:
            number = float(value)
        except (TypeError, ValueError):
            holding["k9"] = None
            return
        if not math.isfinite(number):
            holding["k9"] = None
            return
        holding["k9"] = quantize(min(100.0, max(0.0, number)), places)

    if fetcher is None or len(holdings) < 2:
        for holding in holdings:
            resolve(holding)
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(resolve, holdings))


def fetch_usd_twd(opener=None, timeout: float = 8) -> tuple[float, str] | None:
    try:
        payload = json.loads(
            http_get_bytes("https://api.frankfurter.app/latest?from=USD&to=TWD", timeout=timeout, opener=opener).decode(
                "utf-8"
            )
        )
        rate = float((payload.get("rates") or {}).get("TWD"))
        if 5 <= rate <= 200:
            return rate, clean_text(payload.get("date"))[:32]
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, TypeError, ValueError):
        logging.info("Primary FX endpoint unavailable")
    try:
        payload = json.loads(
            http_get_bytes("https://open.er-api.com/v6/latest/USD", timeout=timeout, opener=opener).decode("utf-8")
        )
        rate = float((payload.get("rates") or {}).get("TWD"))
        if 5 <= rate <= 200:
            stamp = clean_text(payload.get("time_last_update_utc"))[:32]
            return rate, stamp
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, TypeError, ValueError):
        logging.info("Secondary FX endpoint unavailable")
    return None


def previous_fx(previous: dict | None) -> tuple[float, str] | None:
    if not previous:
        return None
    try:
        rate = float(previous.get("fx_usd_twd"))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(rate) or not (5 <= rate <= 200):
        return None
    return rate, clean_text(previous.get("fx_as_of"))[:32]


def _identity(holding: dict) -> dict:
    return {
        "market": holding.get("market") or "",
        "symbol": holding.get("symbol") or "",
        "name": holding.get("name") or "",
    }


def build_review(holdings: list[dict], previous: dict | None) -> dict:
    gainers = sorted(holdings, key=lambda item: (-float(item["unrealized_return_pct"]), item.get("symbol") or ""))
    losers = sorted(holdings, key=lambda item: (float(item["unrealized_return_pct"]), item.get("symbol") or ""))
    positive = [item for item in holdings if float(item["contribution_pct"]) > 0]
    negative = [item for item in holdings if float(item["contribution_pct"]) < 0]
    positive.sort(key=lambda item: (-float(item["contribution_pct"]), item.get("symbol") or ""))
    negative.sort(key=lambda item: (float(item["contribution_pct"]), item.get("symbol") or ""))
    oversold = [item for item in holdings if item.get("k9") is not None and float(item["k9"]) < K9_OVERSOLD]
    overbought = [item for item in holdings if item.get("k9") is not None and float(item["k9"]) > K9_OVERBOUGHT]
    oversold.sort(key=lambda item: (float(item["k9"]), item.get("symbol") or ""))
    overbought.sort(key=lambda item: (-float(item["k9"]), item.get("symbol") or ""))

    def pack(item: dict, field: str) -> dict:
        packed = _identity(item)
        packed[field] = item[field]
        return packed

    added: list[dict] = []
    removed: list[dict] = []
    shifts: list[dict] = []
    if previous is not None:
        previous_rows = previous.get("holdings") or []
        previous_map = {holding_key(item): item for item in previous_rows if isinstance(item, dict)}
        current_map = {holding_key(item): item for item in holdings}
        added = [pack(current_map[key], "weight_pct") for key in current_map if key not in previous_map]
        removed = [pack(previous_map[key], "weight_pct") for key in previous_map if key not in current_map]
        for key, item in current_map.items():
            old = previous_map.get(key)
            if old is None:
                continue
            try:
                before = float(old.get("weight_pct"))
                after = float(item.get("weight_pct"))
            except (TypeError, ValueError):
                continue
            delta = round(after - before, 6)
            if abs(delta) + 1e-9 < WEIGHT_SHIFT_PP:
                continue
            shift = _identity(item)
            shift.update(
                {
                    "from_weight_pct": before,
                    "to_weight_pct": after,
                    "delta_weight_pct": delta,
                }
            )
            shifts.append(shift)
    added.sort(key=lambda item: (-float(item["weight_pct"]), item.get("symbol") or ""))
    removed.sort(key=lambda item: (-float(item["weight_pct"]), item.get("symbol") or ""))
    shifts.sort(key=lambda item: (-abs(float(item["delta_weight_pct"])), item.get("symbol") or ""))
    return {
        "has_previous": previous is not None,
        "top_gainers": [pack(item, "unrealized_return_pct") for item in gainers[:5]],
        "top_losers": [pack(item, "unrealized_return_pct") for item in losers[:5]],
        "top_positive_contributors": [pack(item, "contribution_pct") for item in positive[:5]],
        "top_negative_contributors": [pack(item, "contribution_pct") for item in negative[:5]],
        "k9_oversold": [pack(item, "k9") for item in oversold],
        "k9_overbought": [pack(item, "k9") for item in overbought],
        "changes": {"added": added, "removed": removed, "weight_shifts": shifts},
    }


def build_document(
    holdings: list[dict],
    *,
    portfolio_return_pct: float,
    market_weights_pct: dict,
    as_of: str,
    fx_usd_twd: float | None,
    fx_as_of: str | None,
    previous: dict | None,
    number_places: int | None = 6,
    k9_places: int | None = 4,
    macro: dict | None = None,
    macro_notes: list[str] | None = None,
) -> dict:
    public_holdings = []
    for item in holdings:
        public_holdings.append(
            {
                "market": item["market"],
                "symbol": item.get("symbol") or "",
                "name": item.get("name") or "",
                "weight_pct": quantize(item["weight_pct"], number_places),
                "unrealized_return_pct": quantize(item["unrealized_return_pct"], number_places),
                "contribution_pct": quantize(item["contribution_pct"], number_places),
                "k9": quantize(item.get("k9"), k9_places) if item.get("k9") is not None else None,
                "shares": ark_review._public_shares(item.get("shares")),
                "unrealized_pnl": None if item.get("unrealized_pnl") is None else float(item["unrealized_pnl"]),
                "currency": item.get("currency") if item.get("currency") in {"TWD", "USD"} else None,
            }
        )
    public_holdings.sort(key=lambda item: (-float(item["weight_pct"]), item.get("symbol") or ""))
    document = {
        "schema_version": 1,
        "as_of": as_of,
        "timezone": "Asia/Taipei",
        "portfolio_return_pct": quantize(portfolio_return_pct, number_places),
        "market_weights_pct": {
            "TW": quantize(market_weights_pct["TW"], number_places),
            "US": quantize(market_weights_pct["US"], number_places),
        },
        "holding_count": len(public_holdings),
        "review": build_review(public_holdings, previous),
        "holdings": public_holdings,
    }
    if fx_usd_twd is not None:
        document["fx_usd_twd"] = quantize(fx_usd_twd, 6)
        document["fx_as_of"] = clean_text(fx_as_of)[:32]
    document["ark_review"] = ark_review.build_ark_review(
        public_holdings,
        portfolio_return_pct=float(document["portfolio_return_pct"]),
        market_weights_pct=document["market_weights_pct"],
        macro=macro,
        macro_notes=macro_notes,
    )
    block = document.get("ark_review") or {}
    if isinstance(block.get("macro"), dict):
        block["macro"]["as_of"] = as_of
    return document


def document_from_seed_snapshot(
    snapshot: dict,
    *,
    as_of: str,
    macro: dict | None = None,
    macro_notes: list[str] | None = None,
) -> dict:
    holdings = []
    for item in snapshot.get("holdings") or []:
        holdings.append(
            {
                "market": item["market"],
                "symbol": item.get("symbol") or "",
                "name": item.get("name") or "",
                "weight_pct": item["weight_pct"],
                "unrealized_return_pct": item["unrealized_return_pct"],
                "contribution_pct": item["contribution_pct"],
                "k9": item.get("k9"),
                "shares": item.get("shares"),
                "unrealized_pnl": item.get("unrealized_pnl"),
                "currency": item.get("currency"),
            }
        )
    fx_raw = snapshot.get("usd_twd", snapshot.get("fx_usd_twd"))
    fx_value = None if fx_raw in (None, "") else float(fx_raw)
    return build_document(
        holdings,
        portfolio_return_pct=snapshot["portfolio_return_pct"],
        market_weights_pct=snapshot["market_weights_pct"],
        as_of=as_of,
        fx_usd_twd=fx_value,
        fx_as_of=snapshot.get("fx_date") or snapshot.get("fx_as_of"),
        previous=None,
        number_places=None,
        k9_places=None,
        macro=macro,
        macro_notes=macro_notes,
    )


def symbol_map_from_snapshot(snapshot: dict) -> dict[str, str]:
    pairs = []
    for item in snapshot.get("holdings") or []:
        if item.get("market") == "TW" and item.get("name") and item.get("symbol"):
            pairs.append((str(item["name"]), str(item["symbol"])))
    return dict(sorted(pairs, key=lambda pair: pair[1]))


def market_label(market: str) -> str:
    return {"TW": "台股", "US": "美股"}.get(market, market)


ceil_pct = ark_review.ceil_pct


def fmt_pct(value: float | None, digits: int = 2, signed: bool = True) -> str:
    return ark_review.fmt_pct(value, digits=digits, signed=signed)


def fmt_k9(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{float(value):.1f}"


def format_as_of(as_of: str) -> str:
    try:
        moment = datetime.fromisoformat(as_of)
    except ValueError:
        return as_of
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TAIPEI)
    moment = moment.astimezone(TAIPEI)
    return moment.strftime("%Y-%m-%d %H:%M") + "（台北時間，UTC+8）"


def _append_ranked(lines: list[str], rows: list[dict], field: str, limit: int = 5) -> None:
    if not rows:
        lines.append("無")
        return
    for index, item in enumerate(rows[:limit], start=1):
        lines.append(
            f"{index}. {item.get('symbol') or '—'} {item.get('name') or ''}（{market_label(item.get('market') or '')}）"
            f"{fmt_pct(item.get(field))}"
        )


def _append_k9(lines: list[str], rows: list[dict], limit: int = 10) -> None:
    if not rows:
        lines.append("無")
        return
    shown = rows[:limit]
    for item in shown:
        lines.append(
            f"- {item.get('symbol') or '—'} {item.get('name') or ''}（{market_label(item.get('market') or '')}）"
            f"K9 {fmt_k9(item.get('k9'))}"
        )
    extra = len(rows) - len(shown)
    if extra > 0:
        lines.append(f"- 另有 {extra} 檔")


def render_nova_summary(document: dict) -> str:
    review = document.get("review") or {}
    changes = review.get("changes") or {}
    weights = document.get("market_weights_pct") or {}
    lines = [
        "漢堡方舟復盤",
        f"資料時間：{format_as_of(document.get('as_of') or '')}",
        f"整體報酬（台股＋美股合併）：{fmt_pct(document.get('portfolio_return_pct'))}",
        f"市場權重：台股 {fmt_pct(weights.get('TW'), signed=False)} ／ 美股 {fmt_pct(weights.get('US'), signed=False)}",
        f"持股檔數：{int(document.get('holding_count') or 0)}",
        "",
        "【最強 5 檔】未實現報酬率",
    ]
    _append_ranked(lines, review.get("top_gainers") or [], "unrealized_return_pct")
    lines.extend(["", "【最弱 5 檔】未實現報酬率"])
    _append_ranked(lines, review.get("top_losers") or [], "unrealized_return_pct")
    lines.extend(["", "【主要正貢獻】前 5 名"])
    _append_ranked(lines, review.get("top_positive_contributors") or [], "contribution_pct")
    lines.extend(["", "【主要負貢獻】前 5 名"])
    _append_ranked(lines, review.get("top_negative_contributors") or [], "contribution_pct")
    lines.extend(["", "【K9 低檔】低於 20"])
    _append_k9(lines, review.get("k9_oversold") or [])
    lines.extend(["", "【K9 高檔】高於 80"])
    _append_k9(lines, review.get("k9_overbought") or [])
    lines.extend(["", "【持股變動】"])
    if not review.get("has_previous"):
        lines.append("尚無前期快照可比較。")
    else:
        added = changes.get("added") or []
        removed = changes.get("removed") or []
        shifts = changes.get("weight_shifts") or []
        if not added and not removed and not shifts:
            lines.append("與前次快照相比，沒有新增、移除，也沒有達 0.30 個百分點的權重變動。")
        if added:
            lines.append("新增：")
            for item in added:
                lines.append(
                    f"- {item.get('symbol') or '—'} {item.get('name') or ''}（{market_label(item.get('market') or '')}）"
                    f"權重 {fmt_pct(item.get('weight_pct'), signed=False)}"
                )
        if removed:
            lines.append("移除：")
            for item in removed:
                lines.append(
                    f"- {item.get('symbol') or '—'} {item.get('name') or ''}（{market_label(item.get('market') or '')}）"
                    f"前期權重 {fmt_pct(item.get('weight_pct'), signed=False)}"
                )
        if shifts:
            lines.append("權重變動（絕對值達 0.30 個百分點以上）：")
            for item in shifts:
                delta = float(item.get("delta_weight_pct") or 0)
                lines.append(
                    f"- {item.get('symbol') or '—'} {item.get('name') or ''}（{market_label(item.get('market') or '')}）"
                    f"{fmt_pct(item.get('from_weight_pct'), signed=False)} → {fmt_pct(item.get('to_weight_pct'), signed=False)}"
                    f"（{fmt_pct(delta).rstrip('%')}）"
                )
    ark_review.append_nova(lines, document.get("ark_review") or {})
    lines.extend(
        [
            "",
            "說明：呈現持股結構、報酬率、股數與未實現損益紀錄，不含個人現金部位與帳戶資訊；僅供個人復盤紀錄，非投資建議。",
            "",
        ]
    )
    return "\n".join(lines)


def _clean_holding(item: dict) -> dict:
    market = clean_text(item.get("market")).upper()
    if market not in {"TW", "US"}:
        raise LeakError("holding market is not public TW or US")
    symbol = clean_text(item.get("symbol"))
    name = clean_text(item.get("name"))
    if len(symbol) > 16 or len(name) > 80 or not name:
        raise LeakError("holding identity is not usable")
    cleaned = {
        "market": market,
        "symbol": symbol,
        "name": name,
        "weight_pct": float(item["weight_pct"]),
        "unrealized_return_pct": float(item["unrealized_return_pct"]),
        "contribution_pct": float(item["contribution_pct"]),
        "k9": None if item.get("k9") is None else float(item["k9"]),
    }
    if "shares" in item:
        cleaned["shares"] = ark_review._public_shares(item.get("shares"))
    if "unrealized_pnl" in item and item.get("unrealized_pnl") is not None:
        cleaned["unrealized_pnl"] = float(item["unrealized_pnl"])
    currency = clean_text(item.get("currency")).upper()
    if currency in {"TWD", "USD"}:
        cleaned["currency"] = currency
    return cleaned


def sanitize_document(document: dict) -> dict:
    review_in = document.get("review") or {}
    changes_in = review_in.get("changes") or {}

    def people(rows: list, field: str) -> list[dict]:
        cleaned = []
        for item in rows or []:
            market = clean_text(item.get("market")).upper()
            name = clean_text(item.get("name"))
            if market not in {"TW", "US"} or not name or len(name) > 80:
                continue
            metric = item.get(field)
            cleaned.append(
                {
                    "market": market,
                    "symbol": clean_text(item.get("symbol"))[:16],
                    "name": name,
                    field: None if metric is None else float(metric),
                }
            )
        return cleaned

    shifts = []
    for item in changes_in.get("weight_shifts") or []:
        market = clean_text(item.get("market")).upper()
        name = clean_text(item.get("name"))
        if market not in {"TW", "US"} or not name:
            continue
        shifts.append(
            {
                "market": market,
                "symbol": clean_text(item.get("symbol")),
                "name": name,
                "from_weight_pct": float(item["from_weight_pct"]),
                "to_weight_pct": float(item["to_weight_pct"]),
                "delta_weight_pct": float(item["delta_weight_pct"]),
            }
        )
    clean = {
        "schema_version": 1,
        "as_of": clean_text(document.get("as_of")),
        "timezone": "Asia/Taipei",
        "portfolio_return_pct": float(document["portfolio_return_pct"]),
        "market_weights_pct": {
            "TW": float((document.get("market_weights_pct") or {}).get("TW")),
            "US": float((document.get("market_weights_pct") or {}).get("US")),
        },
        "holding_count": int(document.get("holding_count") or 0),
        "review": {
            "has_previous": bool(review_in.get("has_previous")),
            "top_gainers": people(review_in.get("top_gainers") or [], "unrealized_return_pct"),
            "top_losers": people(review_in.get("top_losers") or [], "unrealized_return_pct"),
            "top_positive_contributors": people(review_in.get("top_positive_contributors") or [], "contribution_pct"),
            "top_negative_contributors": people(review_in.get("top_negative_contributors") or [], "contribution_pct"),
            "k9_oversold": people(review_in.get("k9_oversold") or [], "k9"),
            "k9_overbought": people(review_in.get("k9_overbought") or [], "k9"),
            "changes": {
                "added": people(changes_in.get("added") or [], "weight_pct"),
                "removed": people(changes_in.get("removed") or [], "weight_pct"),
                "weight_shifts": shifts,
            },
        },
        "holdings": [_clean_holding(item) for item in document.get("holdings") or []],
    }
    if "fx_usd_twd" in document and document.get("fx_usd_twd") is not None:
        clean["fx_usd_twd"] = float(document["fx_usd_twd"])
        clean["fx_as_of"] = clean_text(document.get("fx_as_of"))[:32]
    if document.get("ark_review"):
        try:
            clean["ark_review"] = ark_review.public_ark_review(document["ark_review"])
        except RuntimeError as exc:
            raise LeakError("ark review is not publishable") from exc
    if clean["holding_count"] != len(clean["holdings"]):
        clean["holding_count"] = len(clean["holdings"])
    return _ceil_percentages(clean)


def _ceil_percentages(value, key: str = ""):
    if isinstance(value, dict):
        if key.endswith("_pct"):
            return {
                name: ark_review.ceil_pct(float(inner))
                if isinstance(inner, (int, float)) and not isinstance(inner, bool)
                else _ceil_percentages(inner, name)
                for name, inner in value.items()
            }
        return {name: _ceil_percentages(inner, name) for name, inner in value.items()}
    if isinstance(value, list):
        return [_ceil_percentages(inner, key) for inner in value]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if key.endswith("_pct"):
        return ark_review.ceil_pct(float(value))
    return value


def assert_safe_numbers(document: dict) -> None:
    def walk(value, parent_key: str = "") -> None:
        if isinstance(value, dict):
            for key, inner in value.items():
                walk(inner, key)
        elif isinstance(value, list):
            for inner in value:
                walk(inner, parent_key)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if not math.isfinite(number):
                raise LeakError("refusing to write a non-finite number")
            if parent_key == "fx_usd_twd":
                if not (5 <= number <= 200):
                    raise LeakError("refusing to write an unexpected FX quote")
                return
            if parent_key == "index_level":
                if number < 0 or number > 200000:
                    raise LeakError("refusing to write an unexpected index level")
                return
            if parent_key == "shares":
                if number < 0 or number > 1_000_000_000:
                    raise LeakError("refusing to write an unexpected share count")
                return
            if parent_key == "unrealized_pnl":
                if abs(number) > 1_000_000_000_000:
                    raise LeakError("refusing to write an unexpected unrealized result")
                return
            if abs(number) > 1000:
                raise LeakError("refusing to write a number outside percentage scale")

    walk(document)


def assert_no_leaks(text: str) -> None:
    lowered = text.lower()
    for marker in LEAK_MARKERS:
        if marker.lower() in lowered:
            raise LeakError("refusing to write a forbidden marker")
    if re.search(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
        raise LeakError("refusing to write a grouped amount")


def dumps_document(document: dict) -> str:
    clean = sanitize_document(document)
    assert_safe_numbers(clean)
    text = json.dumps(clean, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    assert_no_leaks(text)
    return text


def snapshot_date(as_of: str) -> str:
    try:
        moment = datetime.fromisoformat(as_of)
    except ValueError as exc:
        raise UpdateError("Snapshot timestamp is not valid") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TAIPEI)
    return moment.astimezone(TAIPEI).date().isoformat()


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def persist_document(document: dict, summary: str, data_dir: Path = DATA_DIR, previous: dict | None = None) -> None:
    text = dumps_document(document)
    assert_no_leaks(summary)
    history = data_dir / "history"
    if previous and previous.get("as_of"):
        try:
            previous_day = snapshot_date(str(previous["as_of"]))
            current_day = snapshot_date(str(document["as_of"]))
            previous_path = history / f"{previous_day}.json"
            if previous_day != current_day and not previous_path.exists():
                atomic_write(previous_path, dumps_document(previous))
        except (LeakError, UpdateError):
            logging.error("Skipped archiving the previous snapshot")
    day = snapshot_date(str(document["as_of"]))
    atomic_write(history / f"{day}.json", text)
    atomic_write(data_dir / "latest.json", text)
    atomic_write(data_dir / "nova-summary.txt", summary if summary.endswith("\n") else summary + "\n")


def load_previous(path: Path = LATEST_PATH) -> dict | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        logging.error("Previous snapshot could not be read; comparison will be empty")
        return None
    return payload if isinstance(payload, dict) else None


def now_taipei(now: datetime | None = None) -> datetime:
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(TAIPEI)


def clean_file_id(value: str | None, default: str) -> str:
    file_id = (value or "").strip() or default
    if not FILE_ID_RE.fullmatch(file_id):
        raise UpdateError("Drive file id is not valid")
    return file_id


def drive_query_literal(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return "'" + escaped + "'"


def configured_folder_id() -> str | None:
    """Return the folder to search, or None when folder lookup is turned off.

    A missing or blank ``GOOGLE_DRIVE_FOLDER_ID`` keeps the built-in folder.
    ``-``, ``none``, or ``off`` skips the folder and allows the built-in file ids.
    """
    raw = os.environ.get("GOOGLE_DRIVE_FOLDER_ID")
    if raw is None or not raw.strip():
        return DEFAULT_FOLDER_ID
    text = raw.strip()
    if text.lower() in FOLDER_LOOKUP_OFF:
        return None
    if not FILE_ID_RE.fullmatch(text):
        raise UpdateError("Drive folder id is not valid")
    return text


def select_latest_named_file(files: list, filename: str) -> str | None:
    ranked: list[tuple[str, str]] = []
    for item in files or []:
        if not isinstance(item, dict) or item.get("trashed") is True:
            continue
        if clean_text(item.get("name")) != filename:
            continue
        file_id = clean_text(item.get("id"))
        if not FILE_ID_RE.fullmatch(file_id):
            continue
        ranked.append((clean_text(item.get("modifiedTime")), file_id))
    if not ranked:
        return None
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return ranked[0][1]


def find_latest_file_id(session, folder_id: str, filename: str) -> str | None:
    query = (
        f"{drive_query_literal(folder_id)} in parents and "
        f"name = {drive_query_literal(filename)} and trashed = false"
    )
    response = session.get(
        "https://www.googleapis.com/drive/v3/files",
        params={
            "q": query,
            "orderBy": "modifiedTime desc",
            "pageSize": 10,
            "fields": "files(id,name,modifiedTime,trashed)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        },
        timeout=30,
    )
    if getattr(response, "status_code", 200) >= 400:
        raise UpdateError("Drive folder lookup failed")
    try:
        payload = response.json() or {}
    except Exception as exc:
        raise UpdateError("Drive folder lookup failed") from exc
    return select_latest_named_file(payload.get("files") or [], filename)


def resolve_csv_file_id(session, *, env_name: str, filename: str, fallback_id: str) -> str:
    """Pick a CSV id: explicit env id, else newest file in the folder, else built-in id."""
    explicit = (os.environ.get(env_name) or "").strip()
    if explicit:
        file_id = clean_file_id(explicit, explicit)
        logging.info("Using explicit Drive file id for %s", filename)
        return file_id
    folder_id = configured_folder_id()
    if folder_id is None:
        logging.info("Folder lookup is off; using the built-in file id for %s", filename)
        return fallback_id
    found = find_latest_file_id(session, folder_id, filename)
    if not found:
        raise UpdateError(f"Drive folder has no current file named {filename}")
    logging.info("Using the latest %s from the Drive folder", filename)
    return found


def download_csv(session, file_id: str) -> str:
    meta = session.get(
        f"https://www.googleapis.com/drive/v3/files/{file_id}",
        params={"fields": "mimeType", "supportsAllDrives": "true"},
        timeout=30,
    )
    if getattr(meta, "status_code", 200) >= 400:
        raise UpdateError(f"Drive metadata request failed for {file_id}")
    mime = ""
    if hasattr(meta, "json"):
        body = meta.json() or {}
        mime = clean_text(body.get("mimeType"))
    if mime == SPREADSHEET_MIME:
        response = session.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}/export",
            params={"mimeType": "text/csv"},
            timeout=60,
        )
    else:
        response = session.get(
            f"https://www.googleapis.com/drive/v3/files/{file_id}",
            params={"alt": "media", "supportsAllDrives": "true"},
            timeout=60,
        )
    if getattr(response, "status_code", 200) >= 400:
        raise UpdateError(f"Drive download failed for {file_id}")
    content = response.content
    if isinstance(content, str):
        return content.lstrip("\ufeff")
    return content.decode("utf-8-sig")


def build_drive_session(info: dict):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    credentials = service_account.Credentials.from_service_account_info(info, scopes=[DRIVE_SCOPE])
    return AuthorizedSession(credentials)


def parse_service_account(raw: str) -> dict | None:
    text = (raw or "").strip()
    if not text:
        return None
    candidates = [text]
    try:
        decoded = base64.b64decode(text, validate=True).decode("utf-8")
        candidates.append(decoded)
    except (ValueError, UnicodeDecodeError):
        pass
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and payload.get("client_email") and payload.get("private_key"):
            return payload
    return None


def resolve_fx(previous: dict | None, opener=None) -> tuple[float, str, str]:
    live = fetch_usd_twd(opener=opener)
    if live is not None:
        logging.info("USD/TWD quote loaded from a public endpoint")
        return live[0], live[1], "live"
    cached = previous_fx(previous)
    if cached is not None:
        logging.info("USD/TWD quote falling back to the previous snapshot")
        return cached[0], cached[1], "previous"
    raise UpdateError("USD/TWD quote unavailable and no previous quote is stored")


def run_update(
    *,
    tw_csv: str,
    us_csv: str,
    symbol_map: dict[str, str],
    previous: dict | None,
    fx_rate: float,
    fx_as_of: str,
    now: datetime | None = None,
    k9_fetcher=None,
    macro: dict | None = None,
    macro_fetcher=None,
    macro_notes: list[str] | None = None,
) -> dict:
    raws = merge_raws(parse_tw_csv(tw_csv, symbol_map, fx_rate) + parse_us_csv(us_csv, fx_rate))
    holdings, portfolio_return, weights = percentages_from_raws(raws, places=6)
    attach_k9(holdings, previous, fetcher=k9_fetcher, places=4)
    known = sum(1 for item in holdings if item.get("k9") is not None)
    logging.info("K9 present on %s of %s holdings", known, len(holdings))
    if macro is None and macro_fetcher is not None:
        macro = macro_fetcher({"tw_weight": weights["TW"], "us_weight": weights["US"]})
    moment = now_taipei(now)
    return build_document(
        holdings,
        portfolio_return_pct=portfolio_return,
        market_weights_pct=weights,
        as_of=moment.isoformat(timespec="seconds"),
        fx_usd_twd=fx_rate,
        fx_as_of=fx_as_of,
        previous=previous,
        number_places=6,
        k9_places=4,
        macro=macro,
        macro_notes=macro_notes,
    )


def perform_update(info: dict, data_dir: Path = DATA_DIR, opener=None, now: datetime | None = None) -> dict:
    previous = load_previous(data_dir / "latest.json")
    fx_rate, fx_as_of, _source = resolve_fx(previous, opener=opener)
    previous_macro = ((previous or {}).get("ark_review") or {}).get("macro")
    notes = ark_review.read_macro_notes(data_dir / "macro-notes.json")

    def macro_fetcher(context: dict) -> dict:
        def get_bytes(url: str, timeout: float = 8) -> bytes:
            return http_get_bytes(url, timeout=timeout, opener=opener)

        return ark_review.fetch_macro(get_bytes, previous_macro, context)
    session = build_drive_session(info)
    tw_id = resolve_csv_file_id(
        session,
        env_name="GOOGLE_DRIVE_TW_FILE_ID",
        filename=TW_CSV_FILENAME,
        fallback_id=DEFAULT_TW_FILE_ID,
    )
    us_id = resolve_csv_file_id(
        session,
        env_name="GOOGLE_DRIVE_US_FILE_ID",
        filename=US_CSV_FILENAME,
        fallback_id=DEFAULT_US_FILE_ID,
    )
    tw_csv = download_csv(session, tw_id)
    us_csv = download_csv(session, us_id)
    symbol_map = load_symbol_map()

    def k9_fetcher(market: str, symbol: str) -> float | None:
        return fetch_k9_value(market, symbol, opener=opener)

    document = run_update(
        tw_csv=tw_csv,
        us_csv=us_csv,
        symbol_map=symbol_map,
        previous=previous,
        fx_rate=fx_rate,
        fx_as_of=fx_as_of,
        now=now,
        k9_fetcher=k9_fetcher,
        macro_fetcher=macro_fetcher,
        macro_notes=notes,
    )
    summary = render_nova_summary(document)
    persist_document(document, summary, data_dir=data_dir, previous=previous)
    logging.info("Wrote percentage snapshot with %s holdings", document["holding_count"])
    return document


def main() -> int:
    configure_logging()
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not raw.strip():
        logging.warning(
            "GOOGLE_SERVICE_ACCOUNT_JSON is missing or empty. Leaving public/data unchanged."
        )
        return 0
    info = parse_service_account(raw)
    if info is None:
        logging.error(
            "GOOGLE_SERVICE_ACCOUNT_JSON is not a usable service account key. Leaving public/data unchanged."
        )
        return 0
    try:
        perform_update(info)
    except UpdateError as exc:
        logging.error("%s. Leaving public/data unchanged.", exc)
        return 0
    except LeakError:
        logging.error("Refused to write a non-percentage snapshot. Leaving public/data unchanged.")
        return 0
    except Exception:
        logging.error("Update failed unexpectedly. Leaving public/data unchanged.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
