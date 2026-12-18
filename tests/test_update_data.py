import hashlib
import json
import os
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import update_data as u  # noqa: E402

TW_CSV = """股票名稱,股數,總損益,交易別,成交均價,市價,現值,付出成本,預估損益,報酬率,幣別
測試甲,"27,884","-4,746",現股,"88.5","80","95,000","100,000","-5,000","-4.7%",TWD
測試乙,"2,000","9,999",現股,"50","51.5","103,000","100,000","3,000","2.5%",TWD
幽靈,"10","10",,"10","10","10","10","0","0%",TWD
合計,"29,884","5,253",,"88","80","198,000","200,000","-2,000","-1%",TWD
總資產,"1","1",現股,"1","1","9,999,999","9,999,999","1","1%",TWD
總計,,,,,,,,,
,小計,,,,,,,,,
"""

US_CSV = """代號,股票名稱,最新價,目前庫存,投資損益,報酬率,市場,幣別,均價,可用庫存,庫存成本,現值,含息報酬率
ZZZ,Zeta Test,"90","10","-100","-9%",US,USD,"100","10","1,000","900",-
,合計,,,,,,,,,,,-
總計,總計,1,1,1,1,1,1,1,1,1,1,-
"""

SYMBOLS = {"測試甲": "AAA1", "測試乙": "BBB2", "國泰臺韓科技": "00735"}

LEAK_TOKENS = (
    "100,000",
    "100000",
    "95,000",
    "95000",
    "103,000",
    "9,999,999",
    "9999999",
    "-5,000",
    "-4,746",
    "88.5",
    "51.5",
    "-4.7",
    "2.5%",
    "-9%",
    "付出成本",
    "現值",
    "市價",
    "最新價",
    "庫存成本",
    "含息",
    "$",
    "幽靈",
    "總資產",
)


class ParserTests(unittest.TestCase):
    def test_parse_number_commas_percent_and_parentheses(self):
        self.assertEqual(u.parse_number("27,884"), 27884)
        self.assertEqual(u.parse_number('"-4,746"'), -4746)
        self.assertEqual(u.parse_number("-4,746"), -4746)
        self.assertIsNone(u.parse_number("-"))
        self.assertIsNone(u.parse_number(""))
        self.assertEqual(u.parse_number("(1,234)"), -1234)
        self.assertEqual(u.parse_number(" -12.5% "), -12.5)
        self.assertEqual(u.parse_number("1,234.50"), 1234.5)

    def test_tw_csv_skips_summary_rows_and_prefers_unrealized_pnl(self):
        raws = u.parse_tw_csv(TW_CSV, u.load_symbol_map_from(SYMBOLS), fx=30)
        self.assertEqual([item.symbol for item in raws], ["AAA1", "BBB2"])
        self.assertEqual(raws[0].shares, 27884)
        self.assertEqual(raws[0].unrealized_pnl, -5000)
        self.assertEqual(raws[0].currency, "TWD")
        self.assertEqual(raws[1].shares, 2000)
        self.assertNotIn("100000", repr(raws[0]))
        self.assertNotIn("95000", repr(raws[0]))
        public, portfolio, weights = u.percentages_from_raws(raws[:1] + raws[1:], places=6)
        self.assertAlmostEqual(public[0]["unrealized_return_pct"], -5.0, places=6)

    def test_us_csv_ignores_dash_dividend_yield_and_summary(self):
        text = US_CSV + 'brk/b,Berkshire Example,"400","1","10","1%",US,USD,"390","1","390","400",-\n'
        raws = u.parse_us_csv(text, fx=30)
        symbols = sorted(item.symbol for item in raws)
        self.assertEqual(symbols, ["BRK/B", "ZZZ"])
        zzz = next(item for item in raws if item.symbol == "ZZZ")
        self.assertEqual(zzz.shares, 10)
        self.assertEqual(zzz.unrealized_pnl, -100)
        self.assertEqual(zzz.currency, "USD")
        public, _portfolio, _weights = u.percentages_from_raws([zzz], places=6)
        self.assertAlmostEqual(public[0]["unrealized_return_pct"], -10.0, places=6)
        self.assertEqual(public[0]["unrealized_pnl"], -100)
        self.assertEqual(public[0]["currency"], "USD")
        self.assertEqual(public[0]["shares"], 10)

    def test_symbol_lookup_accepts_traditional_and_simple_tai(self):
        mapped = u.load_symbol_map_from(SYMBOLS)
        self.assertEqual(u.resolve_tw_symbol("國泰台韓科技", mapped), "00735")
        self.assertEqual(u.resolve_tw_symbol("國泰臺韓科技", mapped), "00735")

    def test_duplicate_lots_merge_before_percentages(self):
        first = u._Raw("US", "ZZZ", "Zeta Test", 100, 90, -10)
        second = u._Raw("US", "ZZZ", "Zeta Test", 100, 110, 10)
        merged = u.merge_raws([first, second])
        self.assertEqual(len(merged), 1)
        public, portfolio, _weights = u.percentages_from_raws(merged, places=6)
        self.assertAlmostEqual(portfolio, 0.0, places=6)
        self.assertAlmostEqual(public[0]["weight_pct"], 100.0, places=6)

    def test_empty_estimated_pnl_falls_back_to_total_pnl(self):
        text = (
            "股票名稱,股數,總損益,交易別,成交均價,市價,現值,付出成本,預估損益,報酬率,幣別\n"
            "甲,1,10,現股,1,1,110,100,,10%,TWD\n"
        )
        raws = u.parse_tw_csv(text, {"甲": "AAA"}, fx=30)
        public, _portfolio, _weights = u.percentages_from_raws(raws, places=6)
        self.assertAlmostEqual(public[0]["unrealized_return_pct"], 10.0, places=6)

    def test_share_column_prefers_current_inventory_and_merges_lots(self):
        tw = (
            "股票名稱,股數,總損益,交易別,成交均價,市價,現值,付出成本,預估損益,報酬率,幣別\n"
            "甲,8,-9,現股,1,1,100,109,-9,-8%,TWD\n"
            "甲,3,-2,現股,1,1,40,42,-2,-5%,TWD\n"
        )
        raws = u.merge_raws(u.parse_tw_csv(tw, {"甲": "1111"}, fx=30))
        self.assertEqual(len(raws), 1)
        self.assertEqual(raws[0].shares, 11)
        self.assertEqual(raws[0].unrealized_pnl, -11)
        self.assertEqual(raws[0].currency, "TWD")
        us = (
            "代號,股票名稱,最新價,目前庫存,投資損益,報酬率,市場,幣別,均價,可用庫存,庫存成本,現值,含息報酬率\n"
            "QQQ,Fallback,\"10\",,\"-4.69\",\"-1%\",US,USD,\"10\",\"0.59835\",\"10\",\"9.4\",-\n"
        )
        parsed = u.parse_us_csv(us, fx=32)
        self.assertEqual(parsed[0].shares, 0.59835)
        self.assertEqual(parsed[0].unrealized_pnl, -4.69)
        self.assertEqual(parsed[0].currency, "USD")
        document = {
            "schema_version": 1,
            "as_of": "2026-12-18T08:00:00+08:00",
            "portfolio_return_pct": -0.0008,
            "market_weights_pct": {"TW": 40, "US": 60},
            "holding_count": 1,
            "review": {
                "has_previous": False,
                "top_gainers": [],
                "top_losers": [],
                "top_positive_contributors": [],
                "top_negative_contributors": [],
                "k9_oversold": [],
                "k9_overbought": [],
                "changes": {"added": [], "removed": [], "weight_shifts": []},
            },
            "holdings": [{
                "market": "TW",
                "symbol": "1111",
                "name": "甲",
                "weight_pct": 100,
                "unrealized_return_pct": -0.0057,
                "contribution_pct": -0.0057,
                "k9": 10,
                "shares": 1000,
                "unrealized_pnl": -4746,
                "currency": "TWD",
                "現值": 999,
            }],
        }
        blob = u.dumps_document(document)
        loaded = json.loads(blob)
        holding = loaded["holdings"][0]
        self.assertEqual(holding["shares"], 1000)
        self.assertEqual(holding["unrealized_pnl"], -4746)
        self.assertEqual(holding["currency"], "TWD")
        self.assertNotIn("現值", holding)
        self.assertEqual(loaded["portfolio_return_pct"], -0.01)
        self.assertEqual(u.fmt_pct(0.0008), "+0.01%")
        self.assertEqual(u.fmt_pct(-0.0057), "-0.01%")
        self.assertEqual(u.fmt_pct(0), "0.00%")
        self.assertEqual(u.fmt_pct(1.1), "+1.10%")


class MathAndReviewTests(unittest.TestCase):
    def test_portfolio_percentages_and_leak_free_output(self):
        fx = 30
        raws = u.merge_raws(
            u.parse_tw_csv(TW_CSV, u.load_symbol_map_from(SYMBOLS), fx)
            + [item for item in u.parse_us_csv(US_CSV, fx) if item.symbol == "ZZZ"]
        )
        holdings, portfolio, weights = u.percentages_from_raws(raws, places=6)
        self.assertAlmostEqual(portfolio, -2.173913, places=6)
        self.assertAlmostEqual(weights["TW"], 88.0, places=6)
        self.assertAlmostEqual(weights["US"], 12.0, places=6)
        by_symbol = {item["symbol"]: item for item in holdings}
        self.assertAlmostEqual(by_symbol["AAA1"]["weight_pct"], 42.222222, places=6)
        self.assertAlmostEqual(by_symbol["BBB2"]["weight_pct"], 45.777778, places=6)
        self.assertAlmostEqual(by_symbol["ZZZ"]["weight_pct"], 12.0, places=6)
        self.assertAlmostEqual(by_symbol["AAA1"]["contribution_pct"], -2.173913, places=6)
        self.assertAlmostEqual(by_symbol["BBB2"]["contribution_pct"], 1.304348, places=6)
        self.assertAlmostEqual(by_symbol["ZZZ"]["contribution_pct"], -1.304348, places=6)
        self.assertAlmostEqual(by_symbol["BBB2"]["unrealized_return_pct"], 3.0, places=6)

    def test_weight_shift_threshold_and_membership(self):
        current = [
            {"market": "TW", "symbol": "AAA", "name": "甲", "weight_pct": 10.3, "unrealized_return_pct": 1, "contribution_pct": 0.1, "k9": 10},
            {"market": "TW", "symbol": "BBB", "name": "乙", "weight_pct": 10.29, "unrealized_return_pct": -1, "contribution_pct": -0.1, "k9": 90},
            {"market": "US", "symbol": "NEW", "name": "新", "weight_pct": 1, "unrealized_return_pct": 2, "contribution_pct": 0.2, "k9": None},
        ]
        previous = {
            "holdings": [
                {"market": "TW", "symbol": "AAA", "name": "甲", "weight_pct": 10.0, "unrealized_return_pct": 1, "contribution_pct": 0.1, "k9": 10},
                {"market": "TW", "symbol": "BBB", "name": "乙", "weight_pct": 10.0, "unrealized_return_pct": -1, "contribution_pct": -0.1, "k9": 90},
                {"market": "US", "symbol": "OLD", "name": "舊", "weight_pct": 5, "unrealized_return_pct": 0, "contribution_pct": 0, "k9": 50},
            ]
        }
        review = u.build_review(current, previous)
        shifted = {item["symbol"] for item in review["changes"]["weight_shifts"]}
        self.assertEqual(shifted, {"AAA"})
        self.assertEqual(review["changes"]["added"][0]["symbol"], "NEW")
        self.assertEqual(review["changes"]["removed"][0]["symbol"], "OLD")
        self.assertEqual(u.build_review(current, None)["changes"]["added"], [])
        self.assertFalse(u.build_review(current, None)["has_previous"])

    def test_k9_math_and_yahoo_symbols(self):
        highs = [10, 11, 12, 13, 14, 15, 16, 17, 18]
        lows = [8] * 9
        self.assertAlmostEqual(u.stochastic_k(highs, lows, [13] * 8 + [13]), 50.0)
        self.assertAlmostEqual(u.stochastic_k(highs, lows, [8] * 9), 0.0)
        self.assertAlmostEqual(u.stochastic_k(highs, lows, [18] * 9), 100.0)
        self.assertIsNone(u.stochastic_k(highs[:4], lows[:4], [10] * 4))
        self.assertIsNone(u.stochastic_k([5] * 9, [5] * 9, [5] * 9))
        payload = {
            "chart": {
                "result": [
                    {
                        "indicators": {
                            "quote": [
                                {
                                    "high": [None] + highs,
                                    "low": [None] + lows,
                                    "close": [None] + [13] * 9,
                                }
                            ]
                        }
                    }
                ]
            }
        }
        self.assertAlmostEqual(u.k9_from_chart(payload), 50.0)
        self.assertEqual(u.yahoo_candidates("US", "BRK/B"), ["BRK-B"])
        self.assertEqual(u.yahoo_candidates("TW", "2330"), ["2330.TW", "2330.TWO"])

    def test_k9_fetch_falls_back_without_failing(self):
        holdings = [
            {"market": "TW", "symbol": "AAA1", "name": "測試甲", "weight_pct": 1, "unrealized_return_pct": 1, "contribution_pct": 1, "k9": None},
            {"market": "US", "symbol": "ZZZ", "name": "Zeta", "weight_pct": 1, "unrealized_return_pct": 1, "contribution_pct": 1, "k9": None},
        ]
        previous = {"holdings": [{"market": "US", "symbol": "ZZZ", "name": "Zeta", "k9": 55}]}

        def fetcher(market, symbol):
            if symbol == "AAA1":
                return 12.34567
            raise TimeoutError("offline")

        u.attach_k9(holdings, previous, fetcher=fetcher, places=4)
        self.assertAlmostEqual(holdings[0]["k9"], 12.3457, places=4)
        self.assertEqual(holdings[1]["k9"], 55)

    def test_fx_uses_live_quote_then_previous_snapshot(self):
        def opener(request, timeout=None):
            class Response:
                def read(self):
                    return json.dumps({"rates": {"TWD": 32.5}, "date": "2026-12-18"}).encode()

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            return Response()

        rate, stamp, source = u.resolve_fx(None, opener=opener)
        self.assertEqual(rate, 32.5)
        self.assertEqual(source, "live")
        self.assertEqual(stamp, "2026-12-18")

        def offline(_request, timeout=None):
            raise u.urllib.error.URLError("offline")

        rate, _stamp, source = u.resolve_fx({"fx_usd_twd": 33.12, "fx_as_of": "2026-12-17"}, opener=offline)
        self.assertEqual(rate, 33.12)
        self.assertEqual(source, "previous")
        with self.assertRaises(u.UpdateError):
            u.resolve_fx(None, opener=offline)


class DriveAndPersistTests(unittest.TestCase):
    def test_download_csv_uses_media_or_export(self):
        class Response:
            def __init__(self, payload=None, content=b"", status=200):
                self._payload = payload or {}
                self.content = content
                self.status_code = status

            def json(self):
                return self._payload

        class Session:
            def __init__(self):
                self.urls = []

            def get(self, url, params=None, timeout=None):
                self.urls.append((url, params))
                if params and params.get("fields"):
                    mime = SPREADSHEET if "sheet" in url else "text/csv"
                    return Response({"mimeType": mime})
                return Response(content="代號,股票名稱\n".encode())

        SPREADSHEET = u.SPREADSHEET_MIME
        csv_session = Session()
        text = u.download_csv(csv_session, "csvfile1234567890")
        self.assertIn("代號", text)
        self.assertEqual(csv_session.urls[-1][1]["alt"], "media")

        class SheetSession(Session):
            def get(self, url, params=None, timeout=None):
                self.urls.append((url, params))
                if url.endswith("/export"):
                    return Response(content="代號,股票名稱\nAAA,Name\n".encode())
                return Response({"mimeType": SPREADSHEET})

        sheet_session = SheetSession()
        exported = u.download_csv(sheet_session, "sheetfile123456789")
        self.assertIn("AAA", exported)
        self.assertTrue(any(url.endswith("/export") for url, _params in sheet_session.urls))

    def test_service_account_parser_and_file_ids(self):
        self.assertIsNone(u.parse_service_account(""))
        self.assertIsNone(u.parse_service_account("   "))
        self.assertIsNone(u.parse_service_account("{"))
        self.assertIsNone(u.parse_service_account("{}"))
        info = {"client_email": "a@b.iam.gserviceaccount.com", "private_key": "test-key"}
        raw = json.dumps(info)
        self.assertEqual(u.parse_service_account(raw)["client_email"], info["client_email"])
        encoded = __import__("base64").b64encode(raw.encode()).decode()
        self.assertEqual(u.parse_service_account(encoded)["client_email"], info["client_email"])
        self.assertEqual(u.clean_file_id("", u.DEFAULT_TW_FILE_ID), u.DEFAULT_TW_FILE_ID)
        self.assertEqual(u.clean_file_id(None, u.DEFAULT_US_FILE_ID), u.DEFAULT_US_FILE_ID)
        with self.assertRaises(u.UpdateError):
            u.clean_file_id("short", u.DEFAULT_TW_FILE_ID)

    def test_folder_lookup_uses_newest_non_trashed_name(self):
        files = [
            {
                "id": "olderTwFile12345678901",
                "name": u.TW_CSV_FILENAME,
                "modifiedTime": "2026-12-17T01:00:00.000Z",
                "trashed": False,
            },
            {
                "id": "trashedTwFile123456789",
                "name": u.TW_CSV_FILENAME,
                "modifiedTime": "2026-12-19T01:00:00.000Z",
                "trashed": True,
            },
            {
                "id": "newerTwFile12345678901",
                "name": u.TW_CSV_FILENAME,
                "modifiedTime": "2026-12-18T09:30:00.000Z",
                "trashed": False,
            },
            {
                "id": "otherFile1234567890123",
                "name": "別的.csv",
                "modifiedTime": "2026-12-18T10:00:00.000Z",
                "trashed": False,
            },
        ]
        session = _ListSession(files)
        env = {"GOOGLE_DRIVE_TW_FILE_ID": "", "GOOGLE_DRIVE_FOLDER_ID": ""}
        with patch.dict(os.environ, env, clear=False):
            file_id = u.resolve_csv_file_id(
                session,
                env_name="GOOGLE_DRIVE_TW_FILE_ID",
                filename=u.TW_CSV_FILENAME,
                fallback_id=u.DEFAULT_TW_FILE_ID,
            )
        self.assertEqual(file_id, "newerTwFile12345678901")
        self.assertNotEqual(file_id, u.DEFAULT_TW_FILE_ID)
        params = session.calls[0][1]
        self.assertEqual(params["orderBy"], "modifiedTime desc")
        self.assertIn(u.DEFAULT_FOLDER_ID, params["q"])
        self.assertIn("name = '台股原始庫存.csv'", params["q"])
        self.assertIn("trashed = false", params["q"])
        self.assertIn("in parents", params["q"])

    def test_explicit_file_id_skips_folder_lookup(self):
        session = _ListSession([])
        env = {"GOOGLE_DRIVE_US_FILE_ID": "explicitUsFile123456789"}
        with patch.dict(os.environ, env, clear=False):
            file_id = u.resolve_csv_file_id(
                session,
                env_name="GOOGLE_DRIVE_US_FILE_ID",
                filename=u.US_CSV_FILENAME,
                fallback_id=u.DEFAULT_US_FILE_ID,
            )
        self.assertEqual(file_id, "explicitUsFile123456789")
        self.assertEqual(session.calls, [])

    def test_folder_lookup_off_uses_builtin_file_id(self):
        session = _ListSession(
            [
                {
                    "id": "newerUsFile12345678901",
                    "name": u.US_CSV_FILENAME,
                    "modifiedTime": "2026-12-18T09:30:00.000Z",
                }
            ]
        )
        env = {"GOOGLE_DRIVE_US_FILE_ID": "", "GOOGLE_DRIVE_FOLDER_ID": "-"}
        with patch.dict(os.environ, env, clear=False):
            file_id = u.resolve_csv_file_id(
                session,
                env_name="GOOGLE_DRIVE_US_FILE_ID",
                filename=u.US_CSV_FILENAME,
                fallback_id=u.DEFAULT_US_FILE_ID,
            )
        self.assertEqual(file_id, u.DEFAULT_US_FILE_ID)
        self.assertEqual(session.calls, [])

    def test_empty_folder_does_not_fall_back_to_builtin_id(self):
        session = _ListSession([])
        env = {"GOOGLE_DRIVE_TW_FILE_ID": "  ", "GOOGLE_DRIVE_FOLDER_ID": u.DEFAULT_FOLDER_ID}
        with patch.dict(os.environ, env, clear=False):
            with self.assertRaises(u.UpdateError):
                u.resolve_csv_file_id(
                    session,
                    env_name="GOOGLE_DRIVE_TW_FILE_ID",
                    filename=u.TW_CSV_FILENAME,
                    fallback_id=u.DEFAULT_TW_FILE_ID,
                )

    def test_sanitize_drops_amounts_and_persist_refuses_out_of_scale_numbers(self):
        dirty = {
            "schema_version": 1,
            "as_of": "2026-12-17T23:32:00+08:00",
            "portfolio_return_pct": -1.5,
            "market_weights_pct": {"TW": 40, "US": 60},
            "holding_count": 1,
            "fx_usd_twd": 32.5,
            "fx_as_of": "2026-12-17",
            "cost_twd": 999999,
            "purpose": "secret",
            "usd_twd": "32.500",
            "review": {
                "has_previous": False,
                "top_gainers": [],
                "top_losers": [],
                "top_positive_contributors": [],
                "top_negative_contributors": [],
                "k9_oversold": [],
                "k9_overbought": [],
                "changes": {"added": [], "removed": [], "weight_shifts": []},
            },
            "holdings": [
                {
                    "market": "US",
                    "symbol": "AAA",
                    "name": "Aaa",
                    "weight_pct": 100,
                    "unrealized_return_pct": -1.5,
                    "contribution_pct": -1.5,
                    "k9": 10,
                    "shares": 27884,
                    "現值": 123456,
                }
            ],
        }
        clean = u.sanitize_document(dirty)
        blob = json.dumps(clean, ensure_ascii=False)
        for token in ("999999", "現值", "cost_twd", "purpose", '"usd_twd"', "123456"):
            self.assertNotIn(token, blob)
        self.assertEqual(clean["holdings"][0]["shares"], 27884)
        self.assertNotIn("現值", clean["holdings"][0])
        dirty["holdings"][0]["weight_pct"] = 50000
        with self.assertRaises(u.LeakError):
            u.dumps_document(dirty)

    def test_full_run_writes_percentages_only(self):
        import tempfile

        previous = {
            "schema_version": 1,
            "as_of": "2026-12-16T21:00:00+08:00",
            "timezone": "Asia/Taipei",
            "portfolio_return_pct": -1,
            "market_weights_pct": {"TW": 80, "US": 20},
            "holding_count": 3,
            "fx_usd_twd": 30,
            "fx_as_of": "2026-12-16",
            "holdings": [
                {"market": "TW", "symbol": "AAA1", "name": "測試甲", "weight_pct": 42.0, "unrealized_return_pct": -5, "contribution_pct": -2, "k9": 10},
                {"market": "TW", "symbol": "BBB2", "name": "測試乙", "weight_pct": 40.0, "unrealized_return_pct": 1, "contribution_pct": 1, "k9": 50},
                {"market": "US", "symbol": "OLD", "name": "Old Co", "weight_pct": 18.0, "unrealized_return_pct": -1, "contribution_pct": -1, "k9": 90},
            ],
            "review": {"has_previous": False, "top_gainers": [], "top_losers": [], "top_positive_contributors": [], "top_negative_contributors": [], "k9_oversold": [], "k9_overbought": [], "changes": {"added": [], "removed": [], "weight_shifts": []}},
        }

        def fetcher(market, symbol):
            if symbol == "AAA1":
                return 12.34567
            if symbol == "BBB2":
                raise RuntimeError("offline")
            return None

        document = u.run_update(
            tw_csv=TW_CSV,
            us_csv=US_CSV,
            symbol_map=u.load_symbol_map_from(SYMBOLS),
            previous=previous,
            fx_rate=30,
            fx_as_of="2026-12-18",
            now=datetime(2026, 12, 18, 7, 0, tzinfo=timezone.utc),
            k9_fetcher=fetcher,
        )
        # The fixture also contains BRK/B. Keep the percentage assertions on the three names we care about.
        by_symbol = {item["symbol"]: item for item in document["holdings"]}
        self.assertAlmostEqual(by_symbol["AAA1"]["k9"], 12.3457, places=4)
        self.assertEqual(by_symbol["BBB2"]["k9"], 50)
        self.assertIsNone(by_symbol["ZZZ"]["k9"])
        summary = u.render_nova_summary(document)
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            u.persist_document(document, summary, data_dir=data_dir, previous=previous)
            latest = (data_dir / "latest.json").read_text(encoding="utf-8")
            nova = (data_dir / "nova-summary.txt").read_text(encoding="utf-8")
            history_names = sorted(path.name for path in (data_dir / "history").iterdir())
            self.assertEqual(history_names, ["2026-12-16.json", "2026-12-18.json"])
            blob = latest + nova
            for token in LEAK_TOKENS:
                self.assertNotIn(token, blob)
            self.assertIn("測試甲", nova)
            self.assertIn("新增", nova)
            self.assertIn("ZZZ", nova)
            self.assertIn("移除", nova)
            self.assertIn("OLD", nova)
            self.assertIn("權重變動", nova)
            self.assertNotIn("fx_usd_twd", nova)
            loaded = json.loads(latest)
            self.assertNotIn("usd_twd", loaded)
            self.assertEqual(by_symbol["AAA1"]["shares"], 27884)
            self.assertEqual(by_symbol["AAA1"]["unrealized_pnl"], -5000)
            self.assertEqual(by_symbol["AAA1"]["currency"], "TWD")
            self.assertEqual(by_symbol["ZZZ"]["shares"], 10)
            self.assertEqual(by_symbol["ZZZ"]["unrealized_pnl"], -100)
            self.assertEqual(by_symbol["ZZZ"]["currency"], "USD")
            self.assertNotIn("現值", latest)
            self.assertNotIn("付出成本", latest)
            self.assertNotIn("100,000", latest)
            self.assertNotIn("100000", latest)
            shift_symbols = {item["symbol"] for item in loaded["review"]["changes"]["weight_shifts"]}
            self.assertIn("BBB2", shift_symbols)
            self.assertNotIn("AAA1", shift_symbols)

    def test_missing_secret_leaves_public_data_unchanged(self):
        before = tree_digest(ROOT / "public" / "data")
        env = os.environ.copy()
        env["GOOGLE_SERVICE_ACCOUNT_JSON"] = ""
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "update_data.py")],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        combined = (result.stdout + result.stderr).lower()
        self.assertIn("missing or empty", combined)
        self.assertIn("unchanged", combined)
        self.assertEqual(tree_digest(ROOT / "public" / "data"), before)
        env.pop("GOOGLE_SERVICE_ACCOUNT_JSON", None)
        unset = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "update_data.py")],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(unset.returncode, 0)
        self.assertEqual(tree_digest(ROOT / "public" / "data"), before)


class SeedAndSiteContractTests(unittest.TestCase):
    def test_seed_snapshot_strips_private_fields(self):
        snapshot = {
            "purpose": "historical_private_acceptance_only",
            "csv_sha256": {"a": "b"},
            "usd_twd": "33.120",
            "fx_date": "2026-12-17",
            "portfolio_return_pct": -1.25,
            "market_weights_pct": {"TW": 40, "US": 60},
            "scope": "do not copy",
            "holdings": [
                {
                    "market": "TW",
                    "symbol": "2330",
                    "name": "台積電",
                    "weight_pct": 40,
                    "unrealized_return_pct": 4.2,
                    "contribution_pct": 0.2,
                    "k9": 24.9,
                    "shares": 10,
                    "現值": 999,
                },
                {
                    "market": "US",
                    "symbol": "AAA",
                    "name": "Aaa",
                    "weight_pct": 60,
                    "unrealized_return_pct": -2,
                    "contribution_pct": -1,
                    "k9": 81,
                },
            ],
        }
        document = u.document_from_seed_snapshot(snapshot, as_of="2026-12-17T23:32:00+08:00")
        blob = u.dumps_document(document)
        for token in ("purpose", "csv_sha256", '"usd_twd"', "現值", "do not copy"):
            self.assertNotIn(token, blob)
        published = json.loads(blob)["holdings"]
        tsmc = next(item for item in published if item["symbol"] == "2330")
        self.assertEqual(tsmc["shares"], 10)
        self.assertNotIn("unrealized_pnl", tsmc)
        self.assertIn("fx_usd_twd", json.loads(blob))
        self.assertFalse(json.loads(blob)["review"]["has_previous"])
        self.assertEqual(json.loads(blob)["review"]["changes"]["added"], [])
        summary = u.render_nova_summary(document)
        self.assertIn("尚無前期快照可比較", summary)
        self.assertNotIn("33.12", summary)
        self.assertNotIn("$", summary)

    def test_committed_site_is_percentage_only(self):
        latest_path = ROOT / "public" / "data" / "latest.json"
        nova_path = ROOT / "public" / "data" / "nova-summary.txt"
        history_path = ROOT / "public" / "data" / "history" / "2026-12-18.json"
        symbol_path = ROOT / "scripts" / "tw_symbol_map.json"
        self.assertTrue(latest_path.exists())
        document = json.loads(latest_path.read_text(encoding="utf-8"))
        self.assertEqual(document["holding_count"], 64)
        self.assertEqual(len(document["holdings"]), 64)
        self.assertEqual(document["portfolio_return_pct"], u.ceil_pct(-11.864629))
        self.assertEqual(document["market_weights_pct"]["TW"], u.ceil_pct(34.914363))
        self.assertEqual(document["market_weights_pct"]["US"], u.ceil_pct(65.085637))
        self.assertTrue(document["as_of"].endswith("+08:00"))
        self.assertTrue(document["review"]["has_previous"])
        self.assertEqual(document["review"]["top_gainers"][0]["symbol"], "NVT")
        self.assertEqual(document["review"]["top_losers"][0]["symbol"], "APLD")
        self.assertEqual(document["review"]["k9_overbought"][0]["symbol"], "AVGO")
        allowed_holding_keys = {
            "market",
            "symbol",
            "name",
            "weight_pct",
            "unrealized_return_pct",
            "contribution_pct",
            "k9",
            "shares",
            "unrealized_pnl",
            "currency",
        }
        for holding in document["holdings"]:
            self.assertEqual(set(holding), allowed_holding_keys)
            for key in ("weight_pct", "unrealized_return_pct", "contribution_pct"):
                self.assertLessEqual(abs(holding[key]), 1000)
            if holding["k9"] is not None:
                self.assertGreaterEqual(holding["k9"], 0)
                self.assertLessEqual(holding["k9"], 100)
        tsmc = next(item for item in document["holdings"] if item["symbol"] == "2330")
        self.assertEqual(tsmc["name"], "台積電")
        blob = latest_path.read_text(encoding="utf-8")
        for token in ("$", "現值", "付出成本", "purpose", "csv_sha256", '"usd_twd"', "cost_twd", "pnl_twd"):
            self.assertNotIn(token, blob)
        self.assertEqual(history_path.read_text(encoding="utf-8"), blob)
        nova = nova_path.read_text(encoding="utf-8")
        self.assertIn("漢堡方舟復盤", nova)
        self.assertIn("2026-12-18 19:44", nova)
        self.assertIn("-11.87%", nova)
        self.assertNotIn("+0.000", nova)
        self.assertIsNone(re.search(r"\d\.\d{3,}%", nova))
        self.assertIn("與前次快照相比，沒有新增、移除，也沒有達 0.30 個百分點的權重變動。", nova)
        self.assertIn("正報酬 12 檔，負報酬 52 檔。", nova)
        self.assertIn("1. 先講總結", nova)
        self.assertIn("10. 一句操作結論", nova)
        self.assertNotIn("$", nova)
        self.assertNotIn("fx_usd_twd", nova)
        self.assertEqual([item["id"] for item in document["ark_review"]["sections"]], [
            "summary", "inventory", "structure", "holdings", "ranks",
            "four_questions", "risk", "macro", "final", "conclusion",
        ])
        self.assertEqual(len(document["ark_review"]["holdings_review"]), 64)
        self.assertTrue(document["ark_review"]["one_line"])
        symbols = json.loads(symbol_path.read_text(encoding="utf-8"))
        self.assertEqual(len(symbols), 32)
        self.assertEqual(symbols["台積電"], "2330")
        self.assertEqual(u.resolve_tw_symbol("野村臺灣新科技50", u.load_symbol_map(symbol_path)), "00935")
        self.assertEqual(u.resolve_tw_symbol("野村台灣新科技50", u.load_symbol_map(symbol_path)), "00935")

        page = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "public" / "styles.css").read_text(encoding="utf-8")
        js = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        workflow = (ROOT / ".github" / "workflows" / "update-and-deploy.yml").read_text(encoding="utf-8")
        self.assertIn("漢堡的方舟復盤", page)
        self.assertIn("漢堡的投資雷達", page)
        self.assertIn('href="#s1"', page)
        self.assertIn('href="#s10"', page)
        self.assertIn("https://www.instagram.com/ark_hamburger_lai", page)
        self.assertIn("呈現持股結構、報酬率、股數與未實現損益紀錄，不含個人現金部位與帳戶資訊；僅供個人復盤紀錄，非投資建議。資料更新時間為週一到週五 08:00、16:00（台北時間 UTC+8）。", page)
        self.assertIn("每檔列出股數、報酬率、未實現報酬與檢視重點。", page)
        section4 = page.split('id="s4"', 1)[1].split('id="s5"', 1)[0]
        for label in ("股數", "報酬率", "未實現報酬", "重點與下一步"):
            self.assertIn(label, section4)
        self.assertNotIn("位階", section4)
        self.assertNotIn('data-key="level"', section4)
        section6 = page.split('id="s6"', 1)[1].split('id="s7"', 1)[0]
        self.assertIn("最近是否需要用錢？", section6)
        self.assertIn("是否想提前達成離職目標？", section6)
        self.assertIn("是否想修剪枯枝、提高資金效率？", section6)
        self.assertIn("能接受未實現獲利回吐嗎？", section6)
        self.assertNotIn("升溫調節", section6)
        self.assertNotIn("風控調節", section6)
        self.assertIn("個人備忘錄", js)
        self.assertIn("大盤與本次持股更新一起讀取", js)
        self.assertNotIn("報酬貢獻", section4)
        self.assertNotIn("權重", section4)
        self.assertIn("資料更新時間為週一到週五 08:00、16:00（台北時間 UTC+8）。", page)
        self.assertNotIn("heroLead", page)
        self.assertNotIn("latest.json", page)
        self.assertNotIn("nova-summary.txt", page)
        self.assertIn("正報酬檔數", page)
        self.assertIn("負報酬檔數", page)
        self.assertIn("./data/latest.json", js)
        self.assertNotIn("水上", page + js + nova)
        self.assertNotIn("水下", page + js + nova)
        for start, end in (("4. 各檔檢視", "5. 方舟位階排序"), ("5. 方舟位階排序", "6. 調節四問"), ("6. 調節四問", "7. 風控水位")):
            section = nova.split(start, 1)[1].split(end, 1)[0]
            self.assertIsNone(re.search(r"K9\s*[=:：]?\s*\d", section), section[:240])
            self.assertIsNone(re.search(r"\(K9", section))
        section4 = page.split('id="s4"', 1)[1].split('id="s5"', 1)[0]
        self.assertNotIn("K9", section4)
        self.assertNotIn('data-key="k9"', page)
        self.assertIn("#57d6eb", css)
        self.assertIn(".neg", css)
        self.assertIn(".pos", css)
        self.assertIn(".hero", css)
        self.assertIn(".conclusion", css)
        self.assertNotIn("$", page + css + nova)
        self.assertNotIn("$", js.replace("NT$", "").replace("US$", ""))
        self.assertIn("整體報酬（台股＋美股合併）", page)
        for token in ("openai", "chart.js", "grok", "chatgpt"):
            self.assertNotIn(token, js.lower())
        for cron in ("0 0 * * 1-5", "0 8 * * 1-5"):
            self.assertIn(cron, workflow)
        for cron in ("0 1 * * 1-5", "0 7 * * 1-5", "30 9 * * 1-5", "45 15 * * 1-5"):
            self.assertNotIn(cron, workflow)
        self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", workflow)
        self.assertIn("actions/deploy-pages", workflow)
        self.assertIn("contents: write", workflow)
        source = (ROOT / "scripts" / "update_data.py").read_text(encoding="utf-8")
        for token in ("openai", "anthropic", "grok"):
            self.assertNotIn(token, source.lower())
        banned = ("軍事", "軍方", "軍人", "軍隊", "國防部", "military identity")
        public_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in [
                ROOT / "public" / "index.html",
                ROOT / "public" / "styles.css",
                ROOT / "public" / "app.js",
                nova_path,
                ROOT / "README.md",
                ROOT / "scripts" / "update_data.py",
            ]
        )
        for token in banned:
            self.assertNotIn(token, public_text)


class _ListSession:
    def __init__(self, files):
        self.files = files
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))

        class Response:
            status_code = 200

            def json(self_inner):
                return {"files": self.files}

        return Response()


def tree_digest(path: Path) -> str:
    digest = hashlib.sha256()
    if not path.exists():
        return "missing"
    for item in sorted(path_item for path_item in path.rglob("*") if path_item.is_file()):
        digest.update(str(item.relative_to(path)).encode())
        digest.update(item.read_bytes())
    return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()
