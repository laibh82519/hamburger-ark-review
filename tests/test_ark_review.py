import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import ark_review as ark  # noqa: E402
import update_data as data  # noqa: E402

def _chars(*codes: int) -> str:
    return "".join(chr(code) for code in codes)


BANNED = (
    _chars(0x8ECD, 0x4E8B),
    _chars(0x8ECD, 0x65B9),
    _chars(0x8ECD, 0x4EBA),
    _chars(0x8ECD, 0x968A),
    _chars(0x570B, 0x9632),
    _chars(0x6D, 0x69, 0x6C, 0x69, 0x74, 0x61, 0x72, 0x79),
    _chars(0x73, 0x6F, 0x6C, 0x64, 0x69, 0x65, 0x72),
    "openai",
    "anthropic",
    "grok",
)


def sample_holdings():
    return [
        {"market": "US", "symbol": "NVDA", "name": "NVIDIA Corp", "weight_pct": 9.2, "unrealized_return_pct": -23.5, "contribution_pct": -2.5, "k9": 39.8},
        {"market": "TW", "symbol": "00631L", "name": "元大台灣50正2", "weight_pct": 5.4, "unrealized_return_pct": -29.0, "contribution_pct": -1.9, "k9": 30.0},
        {"market": "US", "symbol": "AVGO", "name": "Broadcom Inc", "weight_pct": 1.2, "unrealized_return_pct": 12.0, "contribution_pct": 0.1, "k9": 83.0},
        {"market": "US", "symbol": "MSFT", "name": "Microsoft Corp", "weight_pct": 4.0, "unrealized_return_pct": 4.0, "contribution_pct": 0.16, "k9": 62.0},
        {"market": "US", "symbol": "XOM", "name": "ExxonMobil Holdings Corp", "weight_pct": 2.0, "unrealized_return_pct": -1.0, "contribution_pct": -0.02, "k9": 40.0},
        {"market": "TW", "symbol": "2330", "name": "台積電", "weight_pct": 3.0, "unrealized_return_pct": 6.0, "contribution_pct": 0.18, "k9": 58.0},
    ]


class ArkReviewTests(unittest.TestCase):
    def test_ten_sections_are_specific_and_private(self):
        review = ark.build_ark_review(
            sample_holdings(),
            portfolio_return_pct=-10.7,
            market_weights_pct={"TW": 35, "US": 65},
        )
        self.assertEqual([item["id"] for item in review["sections"]], [key for key, _title in ark.SECTIONS])
        self.assertEqual(len(review["sections"]), 10)
        self.assertTrue(review["one_line"])
        self.assertIn(review["one_line"], review["summary"]["takeaway"])
        self.assertEqual(review["conclusion"], review["one_line"])
        self.assertEqual(len(review["holdings_review"]), 6)
        self.assertTrue(review["summary"]["paragraphs"])
        self.assertTrue(review["inventory"]["paragraphs"])
        self.assertTrue(review["structure"]["verdict_tag"])
        self.assertIn("NVDA", {item["symbol"] for item in review["ranks"]["adjust_four"]})
        self.assertIn("00631L", {item["symbol"] for item in review["ranks"]["adjust_four"]})
        self.assertIn("AVGO", {item["symbol"] for item in review["ranks"]["high_level"]})
        self.assertIn("2330", {item["symbol"] for item in review["ranks"]["theme_no_edge"]})
        self.assertNotIn("XOM", {item["symbol"] for item in review["ranks"]["theme_no_edge"]})
        self.assertGreaterEqual(len(review["four_questions"]), 2)
        for item in review["four_questions"]:
            for key in ("logic", "efficiency", "alternative", "risk_reward", "action"):
                self.assertTrue(item[key])
            self.assertIn(item["symbol"], item["logic"])
        self.assertIn(review["risk"]["level"], {"偏高", "中等", "可控"})
        self.assertIn("現金", review["risk"]["paragraphs"][-1])
        blob = json.dumps(data.sanitize_document({
            "schema_version": 1,
            "as_of": "2026-12-17T23:32:00+08:00",
            "portfolio_return_pct": -10.7,
            "market_weights_pct": {"TW": 35, "US": 65},
            "holding_count": 6,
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
            "holdings": sample_holdings(),
            "ark_review": review,
        }), ensure_ascii=False)
        for token in ("$", "股數", "現值", "付出成本", "openai", *BANNED[:7]):
            self.assertNotIn(token, blob)
        source = (ROOT / "scripts" / "ark_review.py").read_text(encoding="utf-8").lower()
        for token in BANNED:
            self.assertNotIn(token, source)

    def test_macro_rules_and_offline_fallback(self):
        rising = [100 + index * 0.4 for index in range(80)]
        metrics = ark.metrics_from_closes(rising, "index")
        signal = ark.judge_signal(("twii", "台灣加權指數", "^TWII", "index"), metrics, {"us_weight": 65})
        self.assertEqual(signal["score"], "加分")
        self.assertGreater(signal["index_level"], 100)
        stressed = ark.metrics_from_closes([30] * 80, "vix")
        vix = ark.judge_signal(("vix", "VIX", "^VIX", "vix"), stressed, {})
        self.assertEqual(vix["score"], "扣分")
        yield_metrics = ark.metrics_from_closes([42] * 80, "yield")
        self.assertAlmostEqual(yield_metrics["index_level"], 4.2, places=2)

        def offline(_url, timeout=8):
            raise OSError("offline")

        previous = {
            "signals": [
                {
                    "id": "twii",
                    "name": "台灣加權指數",
                    "symbol": "^TWII",
                    "available": True,
                    "cached": False,
                    "index_level": 28054,
                    "change_1d_pct": -0.4,
                    "change_5d_pct": 1.2,
                    "above_ma20": True,
                    "above_ma60": False,
                    "score": "中性",
                    "note": "沿用上一筆公開指數。",
                }
            ]
        }
        macro = ark.fetch_macro(offline, previous, {"us_weight": 65})
        twii = next(item for item in macro["signals"] if item["id"] == "twii")
        self.assertTrue(twii["cached"])
        self.assertEqual(twii["index_level"], 28054)
        self.assertEqual(macro["source"], "cache")
        sox = next(item for item in macro["signals"] if item["id"] == "sox")
        self.assertFalse(sox["available"])
        self.assertEqual(len(macro["signals"]), 7)
        data.assert_safe_numbers({"index_level": 28054, "change_1d_pct": -0.4})
        with self.assertRaises(data.LeakError):
            data.assert_safe_numbers({"index_level": 9000000})

    def test_optional_notes_skip_unpublishable_lines(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "macro-notes.json"
            path.write_text(
                json.dumps(
                    {
                        "notes": [
                            "聯準會會議前，成長股波動通常變大。",
                            "這句" + _chars(0x8ECD, 0x4E8B) + "不該出現",
                            "$100 不該出現",
                        ]
                    }
                ),
                encoding="utf-8",
            )
            notes = ark.read_macro_notes(path)
        self.assertEqual(notes, ["聯準會會議前，成長股波動通常變大。"])
        self.assertEqual(ark.read_macro_notes(None), [])

    def test_nova_contains_ten_headings(self):
        document = data.document_from_seed_snapshot(
            {
                "portfolio_return_pct": -1,
                "market_weights_pct": {"TW": 40, "US": 60},
                "holdings": sample_holdings(),
            },
            as_of="2026-12-17T23:32:00+08:00",
        )
        summary = data.render_nova_summary(document)
        for title in (
            "1. 先講總結",
            "2. 庫存總覽",
            "3. 部位結構",
            "4. 各檔檢視",
            "5. 方舟位階排序",
            "6. 調節四問",
            "7. 風控水位",
            "8. 搭配時事／總經／大盤",
            "9. 最後總結評估",
            "10. 一句操作結論",
        ):
            self.assertIn(title, summary)
        self.assertNotIn("$", summary)
        self.assertNotIn(_chars(0x8ECD, 0x4E8B), summary)
        self.assertNotIn("水上", summary)
        self.assertNotIn("水下", summary)
        self.assert_no_numeric_k9(summary, "4. 各檔檢視", "5. 方舟位階排序")
        self.assert_no_numeric_k9(summary, "5. 方舟位階排序", "6. 調節四問")
        self.assert_no_numeric_k9(summary, "6. 調節四問", "7. 風控水位")
        self.assertIn("最近是否需要用錢？", summary)
        self.assertNotIn("升溫調節", summary)

    def test_plain_counts_sort_and_section_six_bands(self):
        review = ark.build_ark_review(
            sample_holdings(),
            portfolio_return_pct=-10.7,
            market_weights_pct={"TW": 35, "US": 65},
        )
        blob = json.dumps(review, ensure_ascii=False)
        self.assertNotIn("水上", blob)
        self.assertNotIn("水下", blob)
        lead = review["summary"]["paragraphs"][0]
        self.assertRegex(lead, r"正報酬 \d+ 檔、負報酬 \d+ 檔。$")
        self.assertNotRegex(lead, r"檔、權重")
        inventory = review["inventory"]["paragraphs"][1]
        self.assertRegex(inventory, r"^正報酬 \d+ 檔，負報酬 \d+ 檔。")
        self.assertNotIn("權重", inventory)
        self.assertNotIn("%", inventory)
        prose = "\n".join(
            item[key]
            for item in review["four_questions"]
            for key in ("logic", "efficiency", "alternative", "risk_reward", "action")
        )
        self.assertIsNone(re.search(r"K9\s*[=:：]?\s*\d", prose))
        self.assertIsNone(re.search(r"\(K9", prose))
        self.assertIn("中低位階", prose)
        for row in review["holdings_review"]:
            visible = "\n".join(row[key] or "" for key in ("level_band", "level_note", "logic_note", "size_note"))
            self.assertIsNone(re.search(r"K9\s*[=:：]?\s*\d", visible), visible)
            self.assertIsNone(re.search(r"\(K9", visible), visible)
        ordered = [row["symbol"] for row in review["holdings_review"]]
        self.assertEqual(ordered, ["00631L", "2330", "AVGO", "MSFT", "NVDA", "XOM"])
        mixed = [
            {"market": "US", "symbol": "WDC"},
            {"market": "TW", "symbol": "2330"},
            {"market": "US", "symbol": "AAPL"},
            {"market": "TW", "symbol": "0050"},
            {"market": "US", "symbol": "AMD"},
        ]
        self.assertEqual(
            [row["symbol"] for row in sorted(mixed, key=ark.holding_sort_key)],
            ["0050", "2330", "AAPL", "AMD", "WDC"],
        )
        self.assertEqual(ark.position_level(0), 1)
        self.assertEqual(ark.position_level(11.12), 1)
        self.assertEqual(ark.position_level(55.6), 5)
        self.assertEqual(ark.position_level(83.8), 8)
        self.assertEqual(ark.position_level(100), 9)
        self.assertIsNone(ark.position_level(None))
        self.assertEqual(ark.level_band(13.2)[0], "低位階")
        self.assertEqual(ark.level_band(83.8)[0], "高位階")
        self.assertNotRegex(ark.level_band(83.8)[1], r"\d")
        for relative in ("scripts/ark_review.py", "public/app.js", "public/index.html"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            self.assertNotIn("水上", source)
            self.assertNotIn("水下", source)
        page = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "public" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("heroLead", page)
        self.assertNotIn("heroLead", script)
        self.assertIn("正報酬檔數", page)
        self.assertIn("負報酬檔數", page)
        section4 = page.split('id="s4"', 1)[1].split('id="s5"', 1)[0]
        self.assertNotIn("K9", section4)
        self.assertNotIn("位階", section4)
        self.assertNotIn('data-key="k9"', section4)
        self.assertNotIn('data-key="level"', section4)
        self.assertNotIn("k9Text", script)
        self.assertNotIn('metricCell("K9"', script)
        self.assertIn("個人備忘錄", script)

    def assert_no_numeric_k9(self, text, start, end):
        section = text.split(start, 1)[1].split(end, 1)[0]
        self.assertIsNone(re.search(r"K9\s*[=:：]?\s*\d", section), section[:240])
        self.assertIsNone(re.search(r"\(K9", section))


if __name__ == "__main__":
    unittest.main()
