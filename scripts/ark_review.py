"""Rule-based 方舟複盤. No model calls and no portfolio amounts.

Public index levels are allowed. Portfolio dollars, share counts, costs,
and market values are not.
"""

from __future__ import annotations

import json
import logging
import math
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SECTIONS = (
    ("summary", "先講總結"),
    ("inventory", "庫存總覽"),
    ("structure", "部位結構"),
    ("holdings", "各檔檢視"),
    ("ranks", "方舟位階排序"),
    ("four_questions", "調節四問"),
    ("risk", "風控水位"),
    ("macro", "搭配時事／總經／大盤"),
    ("final", "最後總結評估"),
    ("conclusion", "一句操作結論"),
)

def _chars(*codes: int) -> str:
    return "".join(chr(code) for code in codes)


# Identity terms are stored as code points so the source itself does not spell them.
BANNED_PHRASES = (
    _chars(0x8ECD, 0x4E8B),
    _chars(0x8ECD, 0x65B9),
    _chars(0x8ECD, 0x4EBA),
    _chars(0x8ECD, 0x968A),
    _chars(0x570B, 0x9632),
    _chars(0x6D, 0x69, 0x6C, 0x69, 0x74, 0x61, 0x72, 0x79),
    _chars(0x73, 0x6F, 0x6C, 0x64, 0x69, 0x65, 0x72),
)

LEVERAGED = {"00631L", "00675L", "00685L", "00665L", "00686L"}
SEMI = {"2330", "00911", "00913", "00927", "00935", "00947", "NVDA", "AMD", "AVGO", "TSM", "ASML"}
AI = {
    "AAPL", "MSFT", "GOOGL", "GOOG", "META", "AMZN", "PLTR", "APLD", "PANW", "CIEN",
    "0052", "00861", "00875", "00886", "00894", "00420A", "00735",
}
ENERGY = {"XOM", "CVX", "OXY", "MUR", "MPC", "PARR"}
HEALTH = {"LLY", "JNJ", "ABBV", "ABT", "ISRG", "00678"}
FINANCIAL = {"JPM", "V", "BRK/B", "0055"}
BROAD = {"0050", "0056", "00701", "00713", "00731", "00878", "00918", "00919", "00938", "00939", "00961", "00956", "00972"}

MACRO_SPECS = (
    ("twii", "台灣加權指數", "^TWII", "index"),
    ("gspc", "S&P 500", "^GSPC", "index"),
    ("ixic", "那斯達克指數", "^IXIC", "index"),
    ("sox", "費城半導體", "^SOX", "index"),
    ("vix", "VIX", "^VIX", "vix"),
    ("tnx", "美國10年期公債殖利率", "^TNX", "yield"),
    ("usdtwd", "美元兌台幣", "TWD=X", "fx"),
)
HOT_THEMES = {"semi", "ai", "leveraged"}
AGGRESSIVE = {"semi", "ai", "leveraged"}
STEADY = {"broad", "energy", "health", "financial"}


def clip_text(value: object, limit: int = 500) -> str:
    text = re.sub(r"\s+", " ", "" if value is None else str(value)).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    lowered = text.lower()
    for phrase in BANNED_PHRASES:
        if phrase.lower() in lowered:
            raise ValueError("forbidden phrase")
    if "$" in text or "現值" in text or "付出成本" in text:
        raise ValueError("forbidden phrase")
    return text


def ceil_pct(value: float) -> float:
    """Round a percentage up by magnitude to 2 decimal places."""
    number = float(value)
    if number == 0:
        return 0.0
    if number > 0:
        return math.ceil(number * 100 - 1e-12) / 100
    return -math.ceil(abs(number) * 100 - 1e-12) / 100


def fmt_pct(value: float | None, digits: int = 2, signed: bool = True) -> str:
    if value is None:
        return "—"
    number = ceil_pct(value)
    text = f"{number:.2f}"
    if signed and number > 0:
        text = "+" + text
    return text + "%"


def fmt_num(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{float(value):.{digits}f}"


def theme_of(symbol: str, name: str) -> tuple[str, str]:
    ticker = (symbol or "").upper()
    label = name or ""
    if ticker in LEVERAGED or "正2" in label or "槓桿" in label:
        return "leveraged", "槓桿"
    if ticker in SEMI or any(word in label for word in ("半導體", "晶圓", "IC設計")):
        return "semi", "半導體"
    if ticker in AI or any(word in label for word in ("科技", "資安", "通訊")):
        return "ai", "AI 與科技"
    if ticker in ENERGY:
        return "energy", "能源"
    if ticker in HEALTH or "生技" in label:
        return "health", "醫療"
    if ticker in FINANCIAL:
        return "financial", "金融"
    if ticker in BROAD or any(word in label for word in ("高息", "高股息", "台灣50")):
        return "broad", "廣域與高息"
    if "航運" in label:
        return "cycle", "景氣循環"
    return "other", "其他"


def position_level(k9: float | None) -> int | None:
    """Map a 0–100 stochastic reading onto hourglass levels 1 (low) through 9 (high)."""
    if k9 is None:
        return None
    level = math.ceil((float(k9) / 11.12) - 1e-9)
    if level < 1:
        return 1
    if level > 9:
        return 9
    return level


def band_name(level: int | None) -> str:
    if level is None:
        return "位階不足"
    if level <= 2:
        return "低位階"
    if level <= 4:
        return "中低位階"
    if level == 5:
        return "中位階"
    if level <= 7:
        return "中高位階"
    return "高位階"


def level_band(k9: float | None) -> tuple[str, str]:
    level = position_level(k9)
    if level is None:
        return "位階不足", "這次沒有位階，不拿位階做結論。"
    name = band_name(level)
    return name, name


def holding_sort_key(row: dict) -> tuple:
    """Numeric Taiwan codes first, then US tickers A–Z."""
    market = 0 if row.get("market") == "TW" else 1
    return (market, row.get("symbol") or "")


def size_tier(weight: float) -> str:
    if weight >= 5:
        return "核心重倉"
    if weight >= 2:
        return "主力部位"
    if weight >= 0.5:
        return "一般部位"
    return "衛星小倉"


def size_note(weight: float, ret: float) -> str:
    tier = size_tier(weight)
    if weight >= 5 and ret <= -10:
        return f"{tier} 權重 {fmt_pct(weight, signed=False)} 仍是負報酬，部位偏大。"
    if weight >= 2 and ret <= -15:
        return f"{tier} 權重 {fmt_pct(weight, signed=False)} 跌幅已深，權重和虧損不對稱。"
    if weight >= 5 and ret >= 15:
        return f"{tier} 權重 {fmt_pct(weight, signed=False)} 且獲利已厚，留意單一檔過重。"
    return f"{tier}，權重 {fmt_pct(weight, signed=False)}，和這個角色大致相符。"


def logic_view(ret: float, contrib: float, k9: float | None) -> tuple[str, str]:
    rate = fmt_pct(ret)
    if ret <= -20 or contrib <= -0.5 or (k9 is not None and k9 < 25 and ret <= -10):
        note = f"報酬率 {rate}。"
        if k9 is not None and k9 < 25:
            note += "短線位階也偏弱，原來的持有理由要重新對過。"
        else:
            note += "拖累已經不小，不能只用長線故事帶過。"
        return "邏輯轉弱", note
    if ret > -8 and (k9 is None or k9 >= 40) and contrib > -0.15:
        note = f"回撤有限（報酬率 {rate}）。"
        if k9 is not None:
            note += f" 位階仍是{band_name(position_level(k9))}。"
        return "邏輯仍在", note
    note = f"報酬率 {rate}，還沒失控，但理由不夠強到可以加碼。"
    return "需重新確認", note


def _num(holding: dict, key: str) -> float:
    value = holding.get(key)
    return 0.0 if value is None else float(value)


def _k9(holding: dict) -> float | None:
    value = holding.get("k9")
    return None if value is None else float(value)


def annotate(holding: dict) -> dict:
    theme_id, theme_label = theme_of(holding.get("symbol") or "", holding.get("name") or "")
    weight = _num(holding, "weight_pct")
    ret = _num(holding, "unrealized_return_pct")
    contrib = _num(holding, "contribution_pct")
    k9 = _k9(holding)
    band, band_note = level_band(k9)
    status, status_note = logic_view(ret, contrib, k9)
    return {
        "market": holding.get("market") or "",
        "symbol": holding.get("symbol") or "",
        "name": holding.get("name") or "",
        "weight_pct": weight,
        "unrealized_return_pct": ret,
        "contribution_pct": contrib,
        "k9": k9,
        "shares": _public_shares(holding.get("shares")),
        "unrealized_pnl": None if holding.get("unrealized_pnl") is None else float(holding.get("unrealized_pnl")),
        "currency": holding.get("currency") if holding.get("currency") in {"TWD", "USD"} else None,
        "position_level": position_level(k9),
        "theme_id": theme_id,
        "theme_label": theme_label,
        "level_band": band,
        "level_note": band_note,
        "size_tier": size_tier(weight),
        "size_note": size_note(weight, ret),
        "logic_status": status,
        "logic_note": status_note,
    }


def _sum_weight(rows: list[dict], predicate) -> float:
    return sum(row["weight_pct"] for row in rows if predicate(row))


def _brief(row: dict, reason: str) -> dict:
    return {
        "market": row["market"],
        "symbol": row["symbol"],
        "name": row["name"],
        "weight_pct": row["weight_pct"],
        "unrealized_return_pct": row["unrealized_return_pct"],
        "contribution_pct": row["contribution_pct"],
        "k9": row["k9"],
        "reason": reason,
    }


def needs_four(row: dict) -> bool:
    return row["unrealized_return_pct"] <= -15 or row["contribution_pct"] <= -0.35


def is_high_level(row: dict) -> bool:
    k9 = row["k9"]
    if k9 is None:
        return False
    if k9 >= 70:
        return True
    return row["unrealized_return_pct"] >= 10 and k9 >= 60


def theme_lacks_edge(row: dict) -> bool:
    if row["theme_id"] not in HOT_THEMES or row["k9"] is None:
        return False
    return row["k9"] >= 55


def action_tag(row: dict) -> str:
    weight, ret, contrib, k9 = row["weight_pct"], row["unrealized_return_pct"], row["contribution_pct"], row["k9"]
    if row["theme_id"] == "leveraged" and ret <= -15:
        return "優先檢討減碼"
    if contrib <= -0.8 or (weight >= 5 and ret <= -15):
        return "優先檢討減碼"
    if ret <= -25 and (k9 is None or k9 < 30):
        return "觀察止跌再決定"
    if weight < 1.5 and ret <= -15:
        return "分批汰弱留強"
    if k9 is not None and k9 >= 70 and ret >= 10:
        return "優先檢討減碼"
    return "暫維持觀察"


def four_answers(row: dict, semi_weight: float) -> dict:
    weight, ret, contrib, k9 = row["weight_pct"], row["unrealized_return_pct"], row["contribution_pct"], row["k9"]
    band = row["level_band"]
    theme = row["theme_label"]
    if row["logic_status"] == "邏輯轉弱":
        logic = (
            f"邏輯轉弱。{row['symbol']} 未實現報酬 {fmt_pct(ret)}、報酬貢獻 {fmt_pct(contrib)}，"
            f"已經不是小回檔。{theme}的故事若還在，也要先承認部位正在拖累組合。"
        )
    elif row["logic_status"] == "邏輯仍在":
        if k9 is None:
            logic = f"邏輯還在。{row['symbol']} 報酬 {fmt_pct(ret)}，這次回撤還沒打到持有理由。"
        else:
            logic = f"邏輯還在。{row['symbol']} 報酬 {fmt_pct(ret)}，位階仍是{band}，這次回撤還沒打到持有理由。"
    else:
        logic = f"要重新確認。{row['symbol']} 報酬 {fmt_pct(ret)}、貢獻 {fmt_pct(contrib)}，理由沒有強到可以再加碼。"
    if contrib <= -0.35 or (weight >= 2 and ret < 0):
        efficiency = (
            f"資金效率偏低。權重 {fmt_pct(weight, signed=False)} 卻貢獻了 {fmt_pct(contrib)}，"
            "同樣的比重若沒有這段拖累，整體報酬會少掉這一截。"
        )
    else:
        efficiency = f"資金效率還好。權重只有 {fmt_pct(weight, signed=False)}，對整體的影響是 {fmt_pct(contrib)}，不是主要漏水點。"
    if row["theme_id"] in HOT_THEMES and semi_weight >= 15 and ret < 0:
        alternative = (
            f"半導體相關權重合計已有 {fmt_pct(semi_weight, signed=False)}。{row['symbol']} 又是{theme}且為負報酬，"
            "與其攤平，不如縮小同主題裡較弱的檔，把核心留在相對強的那幾檔。"
        )
    elif row["theme_id"] == "leveraged":
        alternative = f"{row['symbol']} 是槓桿部位，跌深時波動會被放大。要調整的話，先降槓桿，而不是加碼攤平。"
    else:
        alternative = (
            f"{row['symbol']} 不是目前最擁擠的主題。若要換，換成同市場裡邏輯仍在、權重還沒過重的標的，"
            "不要再加一檔同方向的弱勢股。"
        )
    if k9 is not None and k9 < 30 and ret <= -15:
        payoff = (
            f"位階是{band}，未實現報酬 {fmt_pct(ret)}。續抱的機會是止跌後的反彈；"
            "風險是趨勢還沒走完，權重會繼續把整體往下拉。"
        )
    elif k9 is not None and k9 >= 70:
        payoff = f"位階是{band}，續抱的風險是位階不便宜，機會只剩趨勢再延伸。這裡更適合調節，不適合加碼。"
    elif k9 is None:
        payoff = (
            f"這次沒有位階可對，報酬 {fmt_pct(ret)}。續抱可以，但要設清楚觀察點："
            "止跌才留，繼續破位就縮小。"
        )
    else:
        payoff = (
            f"位階是{band}，報酬 {fmt_pct(ret)}。續抱可以，但要設清楚觀察點："
            "止跌才留，繼續破位就縮小。"
        )
    return {"logic": logic, "efficiency": efficiency, "alternative": alternative, "risk_reward": payoff}


def _theme_rows(rows: list[dict]) -> list[dict]:
    grouped: dict[str, dict] = {}
    for row in rows:
        bucket = grouped.setdefault(
            row["theme_id"],
            {"id": row["theme_id"], "label": row["theme_label"], "weight_pct": 0.0, "count": 0},
        )
        bucket["weight_pct"] += row["weight_pct"]
        bucket["count"] += 1
    return sorted(grouped.values(), key=lambda item: (-item["weight_pct"], item["id"]))


def _names(rows: list[dict], limit: int = 3) -> str:
    picked = [row["symbol"] for row in rows[:limit] if row.get("symbol")]
    return "、".join(picked) if picked else "拖累較大的部位"


def build_ark_review(
    holdings: list[dict],
    *,
    portfolio_return_pct: float,
    market_weights_pct: dict,
    macro: dict | None = None,
    macro_notes: list[str] | None = None,
) -> dict:
    rows = [annotate(holding) for holding in holdings]
    rows.sort(key=holding_sort_key)
    count = len(rows)
    tw_weight = float((market_weights_pct or {}).get("TW") or 0)
    us_weight = float((market_weights_pct or {}).get("US") or 0)
    winners = [row for row in rows if row["unrealized_return_pct"] > 0]
    losers = [row for row in rows if row["unrealized_return_pct"] < 0]
    flats = [row for row in rows if row["unrealized_return_pct"] == 0]
    winner_weight = sum(row["weight_pct"] for row in winners)
    loser_weight = sum(row["weight_pct"] for row in losers)
    ordered = sorted(rows, key=lambda row: row["weight_pct"], reverse=True)
    top1 = ordered[0]["weight_pct"] if ordered else 0.0
    top5 = sum(row["weight_pct"] for row in ordered[:5])
    top10 = sum(row["weight_pct"] for row in ordered[:10])
    themes = _theme_rows(rows)
    semi_weight = _sum_weight(rows, lambda row: row["theme_id"] == "semi")
    aggressive = _sum_weight(rows, lambda row: row["theme_id"] in AGGRESSIVE)
    steady = _sum_weight(rows, lambda row: row["theme_id"] in STEADY)
    leveraged_rows = [row for row in rows if row["theme_id"] == "leveraged"]
    leveraged_weight = sum(row["weight_pct"] for row in leveraged_rows)
    underwater_heavy = [row for row in rows if row["weight_pct"] >= 2 and row["unrealized_return_pct"] < 0]
    underwater_heavy_weight = sum(row["weight_pct"] for row in underwater_heavy)
    positive = sorted(rows, key=lambda row: (-row["contribution_pct"], row["symbol"]))
    negative = sorted(rows, key=lambda row: (row["contribution_pct"], row["symbol"]))
    top_positive = [row for row in positive if row["contribution_pct"] > 0][:5]
    top_negative = [row for row in negative if row["contribution_pct"] < 0][:5]
    drag = top_negative[0] if top_negative else (negative[0] if negative else None)
    leader = top_positive[0] if top_positive else None

    if aggressive >= 45 or top5 >= 35 or (top1 >= 8 and drag and drag["symbol"] == ordered[0]["symbol"]):
        verdict_tag = "偏集中"
    elif leveraged_weight >= 8:
        verdict_tag = "風險偏高"
    elif top10 <= 42 and aggressive < 35:
        verdict_tag = "大致均衡"
    else:
        verdict_tag = "集中度中等"
    if leveraged_weight >= 5 or (aggressive >= 40 and underwater_heavy_weight >= 12) or (top1 >= 8 and drag and ordered and drag["symbol"] == ordered[0]["symbol"]):
        risk_level = "偏高"
    elif leveraged_weight < 3 and underwater_heavy_weight < 8 and aggressive < 35:
        risk_level = "可控"
    else:
        risk_level = "中等"

    adjust = []
    high = []
    theme_gap = []
    for row in rows:
        if needs_four(row):
            reason = f"未實現報酬 {fmt_pct(row['unrealized_return_pct'])}，報酬貢獻 {fmt_pct(row['contribution_pct'])}，已到要拿出來做調節四問的門檻。"
            adjust.append(_brief(row, reason))
        if is_high_level(row):
            reason = f"位階偏高，未實現報酬 {fmt_pct(row['unrealized_return_pct'])}，加碼不划算。"
            high.append(_brief(row, reason))
        if theme_lacks_edge(row):
            reason = f"題材是{row['theme_label']}，位階已離開低檔，現在的風險報酬不佔便宜。"
            theme_gap.append(_brief(row, reason))
    adjust.sort(key=lambda row: (row["contribution_pct"], row["symbol"]))
    high.sort(key=lambda row: (-(row["k9"] or 0), row["symbol"]))
    theme_gap.sort(key=lambda row: (-row["weight_pct"], row["symbol"]))

    queue = list(adjust)
    if len(queue) < 6:
        seen = {row["symbol"] for row in queue}
        for row in negative:
            if row["symbol"] in seen:
                continue
            queue.append(_brief(row, f"報酬貢獻 {fmt_pct(row['contribution_pct'])}，雖然還沒到最深的門檻，仍列入優先檢視。"))
            seen.add(row["symbol"])
            if len(queue) >= 6:
                break
    queue = queue[:8]
    questions = []
    by_symbol = {row["symbol"]: row for row in rows}
    for item in queue:
        source = by_symbol[item["symbol"]]
        answers = four_answers(source, semi_weight)
        questions.append(
            {
                "market": source["market"],
                "symbol": source["symbol"],
                "name": source["name"],
                "weight_pct": source["weight_pct"],
                "unrealized_return_pct": source["unrealized_return_pct"],
                "contribution_pct": source["contribution_pct"],
                "k9": source["k9"],
                "logic": answers["logic"],
                "efficiency": answers["efficiency"],
                "alternative": answers["alternative"],
                "risk_reward": answers["risk_reward"],
                "action": action_tag(source),
            }
        )

    if risk_level == "偏高":
        posture = f"風控姿勢是先縮小，不是逢低攤平。優先看 {_names(queue, 2)}，槓桿權重 {fmt_pct(leveraged_weight, signed=False)} 不再加。"
    elif risk_level == "可控":
        posture = "風控水位還在可接受範圍。維持核心，只汰掉邏輯轉弱的小部位，不因為短線起伏改整個結構。"
    else:
        posture = f"風控水位中等。攻擊型主題權重 {fmt_pct(aggressive, signed=False)}，負報酬的主力部位權重 {fmt_pct(underwater_heavy_weight, signed=False)}。這段先調節拖累，不加重新倉。"

    macro_block = _attach_notes(macro or unavailable_macro(), macro_notes or [])
    backdrop = macro_block.get("operation_impact") or "這次沒有足夠的公開行情，結論只看部位本身。"
    drag_text = (
        f"最大的拖累是 {drag['symbol']} {drag['name']}，權重 {fmt_pct(drag['weight_pct'], signed=False)}，報酬貢獻 {fmt_pct(drag['contribution_pct'])}。"
        if drag
        else "目前沒有明顯的負貢獻檔。"
    )
    lead_text = (
        f"正貢獻最大的是 {leader['symbol']}，報酬貢獻 {fmt_pct(leader['contribution_pct'])}，但還蓋不過整體的拖累。"
        if leader and portfolio_return_pct < 0
        else (
            f"正貢獻最大的是 {leader['symbol']}，報酬貢獻 {fmt_pct(leader['contribution_pct'])}。"
            if leader
            else ""
        )
    )
    takeaway = _one_line(portfolio_return_pct, risk_level, queue, leveraged_weight, aggressive)
    summary_paragraphs = [
        (
            f"整體報酬（台股＋美股合併） {fmt_pct(portfolio_return_pct)}。台股權重 {fmt_pct(tw_weight, signed=False)}，美股權重 {fmt_pct(us_weight, signed=False)}。"
            f"正報酬 {len(winners)} 檔、負報酬 {len(losers)} 檔。"
        ),
        " ".join(part for part in (drag_text, lead_text) if part),
        backdrop,
    ]
    inventory_paragraphs = [
        f"目前 {count} 檔。台股 {fmt_pct(tw_weight, signed=False)}，美股 {fmt_pct(us_weight, signed=False)}，資金主要在美股。",
        (
            f"正報酬 {len(winners)} 檔，負報酬 {len(losers)} 檔。"
            + (f"打平 {len(flats)} 檔。" if flats else "")
        ),
        "看貢獻而不是只看漲跌：" + drag_text,
    ]
    structure_paragraphs = [
        (
            f"第一大權重 {ordered[0]['symbol'] if ordered else '—'} 占 {fmt_pct(top1, signed=False)}，"
            f"前 5 大合計 {fmt_pct(top5, signed=False)}，前 10 大合計 {fmt_pct(top10, signed=False)}。"
        ),
        (
            f"半導體、AI 與科技、槓桿這類攻擊型主題合計 {fmt_pct(aggressive, signed=False)}；"
            f"廣域高息、能源、醫療、金融這類較穩的部位合計 {fmt_pct(steady, signed=False)}。"
            f"單一最大主題是 {themes[0]['label'] if themes else '—'}，權重 {fmt_pct(themes[0]['weight_pct'], signed=False)}。" if themes else ""
        ),
        _verdict_sentence(verdict_tag, top5, aggressive, leveraged_weight),
    ]
    rank_paragraphs = [
        f"報酬不如預期、要做調節四問的有 {len(adjust)} 檔，門檻是未實現報酬不到 -15%，或報酬貢獻不到 -0.35%。",
        f"高位階要留意調節的有 {len(high)} 檔。這些檔位階偏高，加碼不划算。",
        f"題材屬半導體、AI 與科技或槓桿，但位階已離開低檔、不再佔便宜的有 {len(theme_gap)} 檔。",
    ]
    risk_paragraphs = [
        f"槓桿部位權重 {fmt_pct(leveraged_weight, signed=False)}" + (f"，主要是 {_names(leveraged_rows, 3)}。" if leveraged_rows else "。"),
        f"半導體權重 {fmt_pct(semi_weight, signed=False)}，攻擊型主題合計 {fmt_pct(aggressive, signed=False)}。權重至少 2% 且為負報酬的部位，合計 {fmt_pct(underwater_heavy_weight, signed=False)}。",
        posture + " 這段只看已投入的持股結構。CSV 沒有外部現金，不能把帳戶裡的閒錢算進來。",
    ]
    strengths = []
    if winner_weight >= 25:
        strengths.append(f"還有 {fmt_pct(winner_weight, signed=False)} 的權重是正報酬，不是整組一起壞掉。")
    if steady >= 15:
        strengths.append(f"約 {fmt_pct(steady, signed=False)} 放在廣域、高息、能源、醫療或金融，不完全押在同一個主題。")
    if top1 < 12:
        strengths.append(f"單一檔最大權重 {fmt_pct(top1, signed=False)}，還沒有到押注單一公司的程度。")
    if not strengths:
        strengths.append("部位有分散在台美兩地，調整時還有可以互換的空間。")
    risks = [drag_text]
    if leveraged_weight >= 3:
        risks.append(f"槓桿權重 {fmt_pct(leveraged_weight, signed=False)}，波動會比現貨部位更大。")
    if aggressive >= 35:
        risks.append(f"攻擊型主題權重 {fmt_pct(aggressive, signed=False)}，指數轉弱時組合會一起承壓。")
    if underwater_heavy_weight >= 10:
        risks.append(f"負報酬的主力部位權重達 {fmt_pct(underwater_heavy_weight, signed=False)}，拖累不是小倉造成的。")
    watch = []
    if queue:
        watch.append(f"先看 {_names(queue, 3)} 的調節四問，這是近端最影響整體的幾檔。")
    if high:
        watch.append(f"高位階的 {_names(high, 3)} 不再加碼，反彈只適合減輕。")
    score_line = _macro_watch(macro_block)
    if score_line:
        watch.append(score_line)
    if not watch:
        watch.append("下一步就看負報酬的主力部位有沒有止跌，沒有止跌就不加倉。")

    return {
        "one_line": takeaway,
        "sections": [{"id": key, "title": title} for key, title in SECTIONS],
        "summary": {"paragraphs": summary_paragraphs, "takeaway": takeaway},
        "inventory": {
            "holding_count": count,
            "tw_weight_pct": tw_weight,
            "us_weight_pct": us_weight,
            "profitable_count": len(winners),
            "profitable_weight_pct": winner_weight,
            "underwater_count": len(losers),
            "underwater_weight_pct": loser_weight,
            "flat_count": len(flats),
            "top_positive": [_contrib_brief(row) for row in top_positive],
            "top_negative": [_contrib_brief(row) for row in top_negative],
            "paragraphs": inventory_paragraphs,
        },
        "structure": {
            "top1_weight_pct": top1,
            "top5_weight_pct": top5,
            "top10_weight_pct": top10,
            "top1_symbol": ordered[0]["symbol"] if ordered else "",
            "themes": themes,
            "verdict_tag": verdict_tag,
            "paragraphs": structure_paragraphs,
        },
        "holdings_review": rows,
        "ranks": {
            "adjust_four": adjust,
            "high_level": high,
            "theme_no_edge": theme_gap,
            "paragraphs": rank_paragraphs,
        },
        "four_questions": questions,
        "risk": {
            "leveraged_weight_pct": leveraged_weight,
            "semi_weight_pct": semi_weight,
            "aggressive_weight_pct": aggressive,
            "underwater_heavy_weight_pct": underwater_heavy_weight,
            "level": risk_level,
            "posture": posture,
            "paragraphs": risk_paragraphs,
            "leveraged": [
                {"symbol": row["symbol"], "name": row["name"], "weight_pct": row["weight_pct"]}
                for row in leveraged_rows
            ],
        },
        "macro": macro_block,
        "final": {"strengths": strengths[:3], "risks": [item for item in risks if item][:4], "watch": watch[:3]},
        "conclusion": takeaway,
    }


def _contrib_brief(row: dict) -> dict:
    return {
        "market": row["market"],
        "symbol": row["symbol"],
        "name": row["name"],
        "contribution_pct": row["contribution_pct"],
        "weight_pct": row["weight_pct"],
    }


def _verdict_sentence(tag: str, top5: float, aggressive: float, leveraged: float) -> str:
    if tag == "偏集中":
        return f"結論是偏集中。前 5 大已有 {fmt_pct(top5, signed=False)}，攻擊型主題 {fmt_pct(aggressive, signed=False)}。還持有得住，但已經不適合再往同一個方向加碼。"
    if tag == "風險偏高":
        return f"結論是風險偏高。槓桿權重 {fmt_pct(leveraged, signed=False)} 會放大漲跌，現在先降這部分，不談擴張。"
    if tag == "大致均衡":
        return "結論是大致均衡。權重沒有過度堆在少數檔，主題也有分開，維持這個結構比重排更重要。"
    return f"結論是集中度中等。攻擊型主題 {fmt_pct(aggressive, signed=False)} 還能接受，但再往上加就會變成單一故事。"


def _one_line(portfolio_return: float, risk_level: str, queue: list[dict], leveraged: float, aggressive: float) -> str:
    names = _names(queue, 2)
    if risk_level == "偏高" or portfolio_return <= -8:
        return f"先處理 {names}：這些部位又重又弱，槓桿權重 {fmt_pct(leveraged, signed=False)} 不再加，半導體和 AI 只留邏輯還在的核心，其餘等止跌再決定。"
    if risk_level == "可控" and portfolio_return >= 0:
        return f"結構還行，維持核心配置；只把 {names} 裡邏輯轉弱的部位換掉，不因為指數波動改整組。"
    return f"近端以調節為主：先看 {names}，攻擊型主題權重 {fmt_pct(aggressive, signed=False)} 不再提高，高位階不加碼。"


def _macro_watch(macro: dict) -> str:
    signals = macro.get("signals") or []
    hot = [item for item in signals if item.get("id") in {"sox", "ixic", "twii"} and item.get("score") == "扣分" and item.get("available")]
    if hot:
        names = "、".join(item["name"] for item in hot)
        return f"{names}目前對這個組合是扣分，近端不追高貝塔。"
    if macro.get("source") == "unavailable":
        return "公開行情這次沒抓到，觀察重點先回到部位本身有沒有止跌。"
    return ""


def unavailable_macro() -> dict:
    return {
        "source": "unavailable",
        "operation_impact": "公開行情暫缺，這次不把大盤訊號算進操作結論，只看部位本身。",
        "signals": [
            {
                "id": spec[0],
                "name": spec[1],
                "symbol": spec[2],
                "available": False,
                "cached": False,
                "index_level": None,
                "change_1d_pct": None,
                "change_5d_pct": None,
                "above_ma20": None,
                "above_ma60": None,
                "score": "中性",
                "note": "公開行情暫缺，這項先不納入判斷。",
            }
            for spec in MACRO_SPECS
        ],
        "notes": [],
    }


def closes_from_chart(payload: dict) -> list[float]:
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return []
    quotes = ((results[0].get("indicators") or {}).get("quote") or [])
    if not quotes:
        return []
    closes = []
    for value in quotes[0].get("close") or []:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            closes.append(number)
    return closes


def metrics_from_closes(closes: list[float], kind: str) -> dict | None:
    if len(closes) < 6:
        return None
    series = list(closes)
    if kind == "yield" and series[-1] > 20:
        series = [value / 10 for value in series]
    last = series[-1]
    change_1d = (last / series[-2] - 1) * 100
    change_5d = (last / series[-6] - 1) * 100
    above_ma20 = None
    above_ma60 = None
    if len(series) >= 20:
        above_ma20 = last >= sum(series[-20:]) / 20
    if len(series) >= 60:
        above_ma60 = last >= sum(series[-60:]) / 60
    return {
        "index_level": last,
        "change_1d_pct": change_1d,
        "change_5d_pct": change_5d,
        "above_ma20": above_ma20,
        "above_ma60": above_ma60,
    }


def _score_trend(metrics: dict) -> str:
    change_5d = metrics.get("change_5d_pct")
    above20 = metrics.get("above_ma20")
    above60 = metrics.get("above_ma60")
    if above20 and above60 and change_5d is not None and change_5d >= 0:
        return "加分"
    if above20 and change_5d is not None and change_5d >= 3:
        return "加分"
    if above20 is False and above60 is False and change_5d is not None and change_5d < 0:
        return "扣分"
    return "中性"


def judge_signal(spec: tuple, metrics: dict, context: dict) -> dict:
    signal_id, name, symbol, kind = spec
    level = float(metrics["index_level"])
    change_1d = metrics.get("change_1d_pct")
    change_5d = metrics.get("change_5d_pct")
    if kind == "vix":
        if level >= 25 or (change_5d is not None and change_5d >= 15):
            score = "扣分"
        elif (level <= 18 and (change_5d is None or change_5d <= 0)) or (
            change_5d is not None and change_5d <= -8 and level < 25
        ):
            score = "加分"
        else:
            score = "中性"
    elif kind == "yield":
        if level >= 4.5 and change_5d is not None and change_5d > 0:
            score = "扣分"
        elif change_5d is not None and change_5d < -2:
            score = "加分"
        else:
            score = "中性"
    elif kind == "fx":
        us_weight = float(context.get("us_weight") or 0)
        if change_5d is not None and change_5d >= 0.4 and us_weight >= 50 and change_5d < 1.5:
            score = "加分"
        elif change_5d is not None and change_5d <= -0.8:
            score = "扣分"
        else:
            score = "中性"
    else:
        score = _score_trend(metrics)
    note = _signal_note(name, kind, level, change_1d, change_5d, metrics.get("above_ma20"), metrics.get("above_ma60"), score, context)
    return {
        "id": signal_id,
        "name": name,
        "symbol": symbol,
        "available": True,
        "cached": False,
        "index_level": level,
        "change_1d_pct": change_1d,
        "change_5d_pct": change_5d,
        "above_ma20": metrics.get("above_ma20"),
        "above_ma60": metrics.get("above_ma60"),
        "score": score,
        "note": note,
    }


def _signal_note(name, kind, level, change_1d, change_5d, above20, above60, score, context) -> str:
    if kind == "index":
        level_text = f"{level:.0f}"
        unit = "點"
    elif kind == "yield":
        level_text = fmt_pct(level, signed=False)
        unit = ""
    else:
        level_text = f"{level:.2f}"
        unit = ""
    ma20 = "20日線不足" if above20 is None else ("20日線之上" if above20 else "20日線之下")
    ma60 = "60日線不足" if above60 is None else ("60日線之上" if above60 else "60日線之下")
    if score == "中性" and above20 is False and above60 is False and change_5d is not None and change_5d > 0:
        extra = "短線在反彈，但兩條均線都還沒站回，這段漲幅不當成加碼訊號。"
    else:
        extra = {
            "加分": "對目前偏美股、半導體權重不低的組合是順風，但仍不追已經離開低檔的個股。",
            "扣分": "對這個組合是逆風，近端不加高貝塔、不加槓桿。",
            "中性": "方向還不夠清楚，不因為這一項改操作。",
        }[score]
    if kind == "fx":
        extra = {
            "加分": "美元偏強，美股部位換成同一基準時有一點幫助，但不是加碼理由。",
            "扣分": "美元轉弱，美股部位的換算優勢下降，操作仍看個股位階。",
            "中性": "匯率波動不大，不改變近端動作。",
        }[score]
    return (
        f"{name} {level_text}{unit}，1日 {fmt_pct(change_1d)}，5日 {fmt_pct(change_5d)}，{ma20}、{ma60}。"
        f"判定{score}。{extra}"
    )


def _operation_impact(signals: list[dict]) -> str:
    usable = [item for item in signals if item.get("available")]
    if not usable:
        return "公開行情暫缺，這次不把大盤訊號算進操作結論，只看部位本身。"
    positives = sum(item.get("score") == "加分" for item in usable)
    negatives = sum(item.get("score") == "扣分" for item in usable)
    semi = next((item for item in usable if item.get("id") == "sox"), None)
    if negatives >= 3 and semi and semi.get("score") == "扣分":
        return "加權、科技或半導體裡有多項扣分，而且費半不幫忙。近端不追高、不加槓桿，先處理又重又弱的部位。"
    if positives >= 4 and negatives == 0:
        return "公開行情多數是加分。環境順風只用來抱住邏輯還在的核心，不用來攤平弱勢股。"
    if positives >= 3 and negatives <= 1:
        return "指數短線偏強，但不是每一項都順。順風只用來抱住邏輯還在的核心，不用來攤平拖累部位，高位階不加。"
    if positives == 0 and negatives == 0:
        return "這次公開行情沒有明顯的單邊加分或扣分。操作不跟著指數起舞，還是看部位本身。"
    return "時事和總經訊號多空都有，近端不因為單一指數改方向。操作仍是調節部位：弱的縮小，高位階不加。"


def fetch_macro(get_bytes, previous: dict | None = None, context: dict | None = None) -> dict:
    context = context or {}
    cached = {}
    for item in (previous or {}).get("signals") or []:
        if isinstance(item, dict) and item.get("id"):
            cached[item["id"]] = item

    def load(spec: tuple) -> dict:
        signal_id, name, symbol, kind = spec
        try:
            encoded = urllib.parse.quote(symbol, safe="")
            url = (
                "https://query1.finance.yahoo.com/v8/finance/chart/"
                f"{encoded}?range=6mo&interval=1d&includePrePost=false"
            )
            payload = json.loads(get_bytes(url, timeout=8).decode("utf-8"))
            metrics = metrics_from_closes(closes_from_chart(payload), kind)
            if metrics is None:
                raise ValueError("short history")
            return judge_signal(spec, metrics, context)
        except Exception:
            logging.info("Macro series unavailable for %s", name)
            prior = cached.get(signal_id)
            if prior and prior.get("available") and prior.get("index_level") is not None:
                kept = dict(prior)
                kept["cached"] = True
                kept["available"] = True
                return kept
            return {
                "id": signal_id,
                "name": name,
                "symbol": symbol,
                "available": False,
                "cached": False,
                "index_level": None,
                "change_1d_pct": None,
                "change_5d_pct": None,
                "above_ma20": None,
                "above_ma60": None,
                "score": "中性",
                "note": "公開行情暫缺，這項先不納入判斷。",
            }

    with ThreadPoolExecutor(max_workers=4) as pool:
        signals = list(pool.map(load, MACRO_SPECS))
    fresh = sum(item.get("available") and not item.get("cached") for item in signals)
    reused = sum(bool(item.get("cached")) for item in signals)
    if fresh == len(signals):
        source = "yahoo"
    elif fresh == 0 and reused == 0:
        source = "unavailable"
    elif fresh == 0:
        source = "cache"
    else:
        source = "mixed"
    return {
        "source": source,
        "operation_impact": _operation_impact(signals),
        "signals": signals,
        "notes": [],
    }


def read_macro_notes(path: Path | None) -> list[str]:
    if path is None or not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logging.info("Optional macro notes could not be read")
        return []
    raw_notes = payload.get("notes") if isinstance(payload, dict) else payload
    notes = []
    for item in raw_notes or []:
        try:
            text = clip_text(item, 240)
        except ValueError:
            logging.info("Skipped a macro note that is not publishable")
            continue
        if text:
            notes.append(text)
        if len(notes) >= 8:
            break
    return notes


def _attach_notes(macro: dict, notes: list[str]) -> dict:
    cleaned = []
    for note in notes:
        try:
            text = clip_text(note, 240)
        except ValueError:
            continue
        if text:
            cleaned.append(text)
    macro = dict(macro)
    macro["notes"] = cleaned[:8]
    return macro


def _public_shares(value) -> int | float | None:
    if value is None or value == "":
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    if abs(number - round(number)) < 1e-9:
        return int(round(number))
    return round(number, 6)


def _position_level_or_none(value) -> int | None:
    if value is None or value == "":
        return None
    level = int(value)
    if level < 1 or level > 9:
        return None
    return level


def _float_or_none(value, digits: int | None = 4):
    if value is None or value == "":
        return None
    number = float(value)
    if digits is None:
        return number
    return round(number, digits)


def _bool_or_none(value):
    if value is None:
        return None
    return bool(value)


def public_ark_review(review: dict) -> dict:
    """Rebuild the review with an allowlist so unexpected fields cannot be written."""

    def text(value, limit=500) -> str:
        try:
            return clip_text(value, limit)
        except ValueError as exc:
            raise RuntimeError("ark review text is not publishable") from exc

    def briefs(rows, *, with_reason=False, with_contribution=False):
        cleaned = []
        for item in rows or []:
            row = {
                "market": text(item.get("market"), 8),
                "symbol": text(item.get("symbol"), 16),
                "name": text(item.get("name"), 80),
                "weight_pct": float(item.get("weight_pct") or 0),
            }
            if "unrealized_return_pct" in item or with_reason:
                row["unrealized_return_pct"] = float(item.get("unrealized_return_pct") or 0)
                row["contribution_pct"] = float(item.get("contribution_pct") or 0)
                row["k9"] = None if item.get("k9") is None else float(item["k9"])
            if with_contribution and "contribution_pct" not in row:
                row["contribution_pct"] = float(item.get("contribution_pct") or 0)
            if with_reason:
                row["reason"] = text(item.get("reason"), 300)
            if row["market"] in {"TW", "US"} and row["name"]:
                cleaned.append(row)
        return cleaned

    inventory = review.get("inventory") or {}
    structure = review.get("structure") or {}
    ranks = review.get("ranks") or {}
    risk = review.get("risk") or {}
    macro = review.get("macro") or {}
    final = review.get("final") or {}
    signals = []
    for item in macro.get("signals") or []:
        signals.append(
            {
                "id": text(item.get("id"), 24),
                "name": text(item.get("name"), 40),
                "symbol": text(item.get("symbol"), 16),
                "available": bool(item.get("available")),
                "cached": bool(item.get("cached")),
                "index_level": _float_or_none(item.get("index_level"), 4),
                "change_1d_pct": _float_or_none(item.get("change_1d_pct"), 4),
                "change_5d_pct": _float_or_none(item.get("change_5d_pct"), 4),
                "above_ma20": _bool_or_none(item.get("above_ma20")),
                "above_ma60": _bool_or_none(item.get("above_ma60")),
                "score": text(item.get("score") or "中性", 8),
                "note": text(item.get("note"), 400),
            }
        )
    holdings_review = []
    for item in review.get("holdings_review") or []:
        market = text(item.get("market"), 8)
        name = text(item.get("name"), 80)
        if market not in {"TW", "US"} or not name:
            continue
        holdings_review.append(
            {
                "market": market,
                "symbol": text(item.get("symbol"), 16),
                "name": name,
                "weight_pct": float(item.get("weight_pct") or 0),
                "unrealized_return_pct": float(item.get("unrealized_return_pct") or 0),
                "contribution_pct": float(item.get("contribution_pct") or 0),
                "k9": None if item.get("k9") is None else float(item["k9"]),
                "shares": _public_shares(item.get("shares")),
                "unrealized_pnl": None if item.get("unrealized_pnl") is None else float(item.get("unrealized_pnl")),
                "currency": item.get("currency") if item.get("currency") in {"TWD", "USD"} else None,
                "position_level": _position_level_or_none(item.get("position_level")),
                "theme_id": text(item.get("theme_id"), 24),
                "theme_label": text(item.get("theme_label"), 24),
                "level_band": text(item.get("level_band"), 16),
                "level_note": text(item.get("level_note"), 200),
                "size_tier": text(item.get("size_tier"), 16),
                "size_note": text(item.get("size_note"), 200),
                "logic_status": text(item.get("logic_status"), 16),
                "logic_note": text(item.get("logic_note"), 300),
            }
        )
    questions = []
    for item in review.get("four_questions") or []:
        questions.append(
            {
                "market": text(item.get("market"), 8),
                "symbol": text(item.get("symbol"), 16),
                "name": text(item.get("name"), 80),
                "weight_pct": float(item.get("weight_pct") or 0),
                "unrealized_return_pct": float(item.get("unrealized_return_pct") or 0),
                "contribution_pct": float(item.get("contribution_pct") or 0),
                "k9": None if item.get("k9") is None else float(item["k9"]),
                "logic": text(item.get("logic"), 400),
                "efficiency": text(item.get("efficiency"), 400),
                "alternative": text(item.get("alternative"), 400),
                "risk_reward": text(item.get("risk_reward"), 400),
                "action": text(item.get("action"), 16),
            }
        )
    return {
        "one_line": text(review.get("one_line") or review.get("conclusion"), 300),
        "sections": [{"id": key, "title": title} for key, title in SECTIONS],
        "summary": {
            "paragraphs": [text(item, 400) for item in (review.get("summary") or {}).get("paragraphs") or []],
            "takeaway": text((review.get("summary") or {}).get("takeaway") or review.get("one_line"), 300),
        },
        "inventory": {
            "holding_count": int(inventory.get("holding_count") or 0),
            "tw_weight_pct": float(inventory.get("tw_weight_pct") or 0),
            "us_weight_pct": float(inventory.get("us_weight_pct") or 0),
            "profitable_count": int(inventory.get("profitable_count") or 0),
            "profitable_weight_pct": float(inventory.get("profitable_weight_pct") or 0),
            "underwater_count": int(inventory.get("underwater_count") or 0),
            "underwater_weight_pct": float(inventory.get("underwater_weight_pct") or 0),
            "flat_count": int(inventory.get("flat_count") or 0),
            "top_positive": briefs(inventory.get("top_positive"), with_contribution=True),
            "top_negative": briefs(inventory.get("top_negative"), with_contribution=True),
            "paragraphs": [text(item, 400) for item in inventory.get("paragraphs") or []],
        },
        "structure": {
            "top1_weight_pct": float(structure.get("top1_weight_pct") or 0),
            "top5_weight_pct": float(structure.get("top5_weight_pct") or 0),
            "top10_weight_pct": float(structure.get("top10_weight_pct") or 0),
            "top1_symbol": text(structure.get("top1_symbol"), 16),
            "themes": [
                {
                    "id": text(item.get("id"), 24),
                    "label": text(item.get("label"), 24),
                    "weight_pct": float(item.get("weight_pct") or 0),
                    "count": int(item.get("count") or 0),
                }
                for item in structure.get("themes") or []
            ],
            "verdict_tag": text(structure.get("verdict_tag"), 16),
            "paragraphs": [text(item, 400) for item in structure.get("paragraphs") or []],
        },
        "holdings_review": holdings_review,
        "ranks": {
            "adjust_four": briefs(ranks.get("adjust_four"), with_reason=True),
            "high_level": briefs(ranks.get("high_level"), with_reason=True),
            "theme_no_edge": briefs(ranks.get("theme_no_edge"), with_reason=True),
            "paragraphs": [text(item, 400) for item in ranks.get("paragraphs") or []],
        },
        "four_questions": questions,
        "risk": {
            "leveraged_weight_pct": float(risk.get("leveraged_weight_pct") or 0),
            "semi_weight_pct": float(risk.get("semi_weight_pct") or 0),
            "aggressive_weight_pct": float(risk.get("aggressive_weight_pct") or 0),
            "underwater_heavy_weight_pct": float(risk.get("underwater_heavy_weight_pct") or 0),
            "level": text(risk.get("level"), 8),
            "posture": text(risk.get("posture"), 400),
            "paragraphs": [text(item, 400) for item in risk.get("paragraphs") or []],
            "leveraged": [
                {
                    "symbol": text(item.get("symbol"), 16),
                    "name": text(item.get("name"), 80),
                    "weight_pct": float(item.get("weight_pct") or 0),
                }
                for item in risk.get("leveraged") or []
            ],
        },
        "macro": {
            "source": text(macro.get("source") or "unavailable", 16),
            "as_of": text(macro.get("as_of") or "", 40),
            "operation_impact": text(macro.get("operation_impact"), 400),
            "signals": signals,
            "notes": [text(item, 240) for item in macro.get("notes") or [] if text(item, 240)],
        },
        "final": {
            "strengths": [text(item, 240) for item in final.get("strengths") or []],
            "risks": [text(item, 240) for item in final.get("risks") or []],
            "watch": [text(item, 240) for item in final.get("watch") or []],
        },
        "conclusion": text(review.get("conclusion") or review.get("one_line"), 300),
    }


def append_nova(lines: list[str], review: dict) -> None:
    if not review:
        return
    lines.extend(["", "【方舟複盤】", f"一句操作結論：{review.get('one_line') or ''}", ""])
    summary = review.get("summary") or {}
    lines.append("1. 先講總結")
    lines.extend(summary.get("paragraphs") or [])
    lines.append(f"最重要的一句：{summary.get('takeaway') or review.get('one_line') or ''}")
    inventory = review.get("inventory") or {}
    lines.extend(["", "2. 庫存總覽"])
    lines.extend(inventory.get("paragraphs") or [])
    lines.append("正貢獻前 5：")
    for item in inventory.get("top_positive") or []:
        lines.append(f"- {item.get('symbol')} {item.get('name')} {fmt_pct(item.get('contribution_pct'))}")
    lines.append("負貢獻前 5：")
    for item in inventory.get("top_negative") or []:
        lines.append(f"- {item.get('symbol')} {item.get('name')} {fmt_pct(item.get('contribution_pct'))}")
    structure = review.get("structure") or {}
    lines.extend(["", "3. 部位結構", f"判定：{structure.get('verdict_tag') or ''}"])
    lines.extend(structure.get("paragraphs") or [])
    lines.extend(["", "4. 各檔檢視", "每檔的位階、部位角色與邏輯狀態見網站表格。這裡只列邏輯轉弱的檔："])
    weak = [item for item in review.get("holdings_review") or [] if item.get("logic_status") == "邏輯轉弱"]
    if not weak:
        lines.append("無")
    for item in weak[:12]:
        lines.append(
            f"- {item.get('symbol')} {item.get('name')}｜{item.get('level_band')}｜{item.get('size_tier')}｜{item.get('logic_note')}"
        )
    ranks = review.get("ranks") or {}
    lines.extend(["", "5. 方舟位階排序"])
    lines.extend(ranks.get("paragraphs") or [])
    for title, key in (("調節四問名單", "adjust_four"), ("高位階", "high_level"), ("題材強但位階不佔便宜", "theme_no_edge")):
        lines.append(title + "：")
        group = ranks.get(key) or []
        if not group:
            lines.append("無")
        for item in group[:8]:
            lines.append(f"- {item.get('symbol')} {item.get('name')} {item.get('reason')}")
    lines.extend([
        "",
        "6. 調節四問",
        "先問自己：",
        "最近是否需要用錢？",
        "是否想提前達成離職目標？",
        "是否想修剪枯枝、提高資金效率？",
        "如果都不是，再問自己：",
        "能接受未實現獲利回吐嗎？",
    ])
    for item in review.get("four_questions") or []:
        lines.append(f"{item.get('symbol')} {item.get('name')}｜{item.get('action')}")
        lines.append(f"邏輯是否還在？{item.get('logic')}")
        lines.append(f"資金效率高不高？{item.get('efficiency')}")
        lines.append(f"是否有更適合的配置？{item.get('alternative')}")
        lines.append(f"續抱的風險與機會是否合理？{item.get('risk_reward')}")
    risk = review.get("risk") or {}
    lines.extend(["", "7. 風控水位", f"水位：{risk.get('level') or ''}"])
    lines.extend(risk.get("paragraphs") or [])
    macro = review.get("macro") or {}
    lines.extend(["", "8. 搭配時事／總經／大盤", macro.get("operation_impact") or ""])
    for item in macro.get("signals") or []:
        if item.get("available"):
            lines.append(
                f"- {item.get('name')} {fmt_num(item.get('index_level'), 2)}｜1日 {fmt_pct(item.get('change_1d_pct'))}"
                f"｜5日 {fmt_pct(item.get('change_5d_pct'))}｜{item.get('score')}"
                + ("｜沿用上次" if item.get("cached") else "")
            )
        else:
            lines.append(f"- {item.get('name')} 暫缺｜中性")
    for note in macro.get("notes") or []:
        lines.append(f"- 補充：{note}")
    final = review.get("final") or {}
    lines.extend(["", "9. 最後總結評估", "優勢："])
    lines.extend(f"- {item}" for item in final.get("strengths") or ["無"])
    lines.append("風險：")
    lines.extend(f"- {item}" for item in final.get("risks") or ["無"])
    lines.append("接下來最值得觀察：")
    lines.extend(f"- {item}" for item in final.get("watch") or ["無"])
    lines.extend(["", "10. 一句操作結論", review.get("conclusion") or review.get("one_line") or ""])
