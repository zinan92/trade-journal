"""四级别联图分析引擎（1W / 4H / 15M / 5M）：
- 周线 (1wk)：标注极大区间高低点、当前位置百分位，并判断强趋势 vs 震荡行情
- 4 小时 (4h)：标注中级区间高低点、中期位置百分位与均线方向
- 15 分钟 (15m) & 5 分钟 (5m)：仅识别高置信度经典形态（双底/W底、双顶/M顶、头肩底/头肩顶、N字形；看不出则留空不强行画线），
  并结合 4H/15m/5m 均线与高低点结构给出透明的 Entry / SL / TP1 / TP2 计划与理由。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import market, signals

MTF_INTERVALS = ("1wk", "4h", "15m", "5m")

# 每个级别用于展示的 K 线截断上限（保证 EMA200 充分预热）
MTF_BAR_LIMITS: dict[str, int] = {
    "1wk": 260,
    "4h": 300,
    "15m": 260,
    "5m": 260,
}


def _calc_ema_last(closes: list[float], period: int) -> float | None:
    if len(closes) < period or period <= 0:
        return None
    k = 2.0 / (period + 1)
    ema = sum(closes[:period]) / period
    for v in closes[period:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def _calc_ema_series(closes: list[float], period: int) -> list[float]:
    if len(closes) < period or period <= 0:
        return []
    k = 2.0 / (period + 1)
    ema = sum(closes[:period]) / period
    out = [ema]
    for v in closes[period:]:
        ema = v * k + ema * (1.0 - k)
        out.append(ema)
    return out


def _calc_atr(bars: list[dict[str, Any]], period: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    trs: list[float] = []
    start = max(1, len(bars) - period)
    for i in range(start, len(bars)):
        h = float(bars[i]["high"])
        l = float(bars[i]["low"])
        pc = float(bars[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def _round_px(v: float) -> float:
    av = abs(v)
    if av >= 1000:
        return round(v, 2)
    if av >= 10:
        return round(v, 2)
    if av >= 1:
        return round(v, 3)
    return round(v, 4)


def _position_label(pct: float) -> str:
    if pct >= 78:
        return "高位区"
    if pct >= 58:
        return "偏高位"
    if pct >= 42:
        return "中轴区"
    if pct >= 22:
        return "偏低位"
    return "低位区"


def _analyze_range_and_regime(
    bars: list[dict[str, Any]],
    *,
    lookback: int,
    level_name: str,
) -> dict[str, Any]:
    """计算区间最高/最低点、当前百分位位置，以及强趋势 vs 震荡定性。"""
    if not bars:
        return {
            "rangeHigh": None,
            "rangeLow": None,
            "rangeHighTime": None,
            "rangeLowTime": None,
            "positionPct": 50.0,
            "positionLabel": "--",
            "regime": "unknown",
            "regimeLabel": "数据不足",
            "summary": "暂无足够 K 线数据",
            "emas": {},
            "atr": 0.0,
            "atrPct": 0.0,
        }

    window = bars[-lookback:] if len(bars) > lookback else bars
    hi_bar = max(window, key=lambda b: float(b["high"]))
    lo_bar = min(window, key=lambda b: float(b["low"]))
    r_hi = float(hi_bar["high"])
    r_lo = float(lo_bar["low"])
    px = float(bars[-1]["close"])
    span = max(r_hi - r_lo, 1e-9)
    pos_pct = max(0.0, min(100.0, round((px - r_lo) / span * 100.0, 1)))
    pos_lbl = _position_label(pos_pct)

    closes = [float(b["close"]) for b in bars]
    e20 = _calc_ema_last(closes, 20)
    e50 = _calc_ema_last(closes, 50)
    e100 = _calc_ema_last(closes, 100)
    e200 = _calc_ema_last(closes, 200)
    e20_series = _calc_ema_series(closes, 20)
    e20_slope = 0.0
    if len(e20_series) >= 5 and e20_series[-5] > 0:
        e20_slope = (e20_series[-1] / e20_series[-5] - 1.0) * 100.0

    atr = _calc_atr(bars, 14)
    atr_pct = round((atr / px * 100.0), 2) if px > 0 else 0.0

    # 趋势 vs 震荡判定
    bull_stack = bool(e20 and e50 and px > e20 > e50 and (not e100 or e50 > e100))
    bear_stack = bool(e20 and e50 and px < e20 < e50 and (not e100 or e50 < e100))

    if bull_stack and e20_slope >= 0.6 and pos_pct >= 55:
        regime = "strong_uptrend"
        regime_label = "强多头趋势"
        bias = "bullish"
    elif bear_stack and e20_slope <= -0.6 and pos_pct <= 45:
        regime = "strong_downtrend"
        regime_label = "强空头趋势"
        bias = "bearish"
    elif e20 and e50 and e20 > e50 and px < e20:
        regime = "pullback_range"
        regime_label = "多头回踩 · 震荡整理"
        bias = "neutral"
    elif e20 and e50 and e20 < e50 and px > e20:
        regime = "rebound_range"
        regime_label = "空头反弹 · 震荡修复"
        bias = "neutral"
    elif e20 and e50 and px > e20 and px > e50:
        regime = "bullish_bias"
        regime_label = "偏多修复"
        bias = "bullish"
    elif e20 and e50 and px < e20 and px < e50:
        regime = "bearish_bias"
        regime_label = "偏空承压"
        bias = "bearish"
    else:
        regime = "range"
        regime_label = "箱体震荡行情"
        bias = "neutral"

    summary = (
        f"{level_name}位于{pos_lbl}（{pos_pct:.0f}%）· {regime_label} · "
        f"区间 {_round_px(r_lo)} – {_round_px(r_hi)}"
    )

    return {
        "rangeHigh": _round_px(r_hi),
        "rangeHighTime": int(hi_bar["time"]),
        "rangeLow": _round_px(r_lo),
        "rangeLowTime": int(lo_bar["time"]),
        "positionPct": pos_pct,
        "positionLabel": pos_lbl,
        "regime": regime,
        "regimeLabel": regime_label,
        "bias": bias,
        "summary": summary,
        "emas": {
            "ema20": _round_px(e20) if e20 is not None else None,
            "ema50": _round_px(e50) if e50 is not None else None,
            "ema100": _round_px(e100) if e100 is not None else None,
            "ema200": _round_px(e200) if e200 is not None else None,
        },
        "atr": _round_px(atr),
        "atrPct": atr_pct,
    }


def _extract_pivots(bars: list[dict[str, Any]], left: int = 3, right: int = 3) -> list[dict[str, Any]]:
    """提取局部高低拐点并交替去重（相邻同向只保留更极端的一点）。"""
    n = len(bars)
    if n < left + right + 3:
        return []
    raw: list[dict[str, Any]] = []
    for i in range(left, n - right):
        hi = float(bars[i]["high"])
        lo = float(bars[i]["low"])
        is_hi = all(hi >= float(bars[j]["high"]) for j in range(i - left, i + right + 1) if j != i)
        is_lo = all(lo <= float(bars[j]["low"]) for j in range(i - left, i + right + 1) if j != i)
        if is_hi and not is_lo:
            raw.append({"idx": i, "time": int(bars[i]["time"]), "price": hi, "kind": "H"})
        elif is_lo and not is_hi:
            raw.append({"idx": i, "time": int(bars[i]["time"]), "price": lo, "kind": "L"})

    # 交替压缩：连续多个 H 只留最高，连续多个 L 只留最低
    pivots: list[dict[str, Any]] = []
    for p in raw:
        if not pivots:
            pivots.append(p)
            continue
        if pivots[-1]["kind"] == p["kind"]:
            if p["kind"] == "H" and p["price"] >= pivots[-1]["price"]:
                pivots[-1] = p
            elif p["kind"] == "L" and p["price"] <= pivots[-1]["price"]:
                pivots[-1] = p
        else:
            pivots.append(p)
    return pivots


def detect_classic_pattern(bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """高置信度经典形态识别（仅看近 96 根 K 线；看不出则诚实返回 None）。

    支持：
    - 头肩底 / 头肩顶
    - W 底（双底） / M 顶（双顶）
    - N 字形多头 / N 字形空头
    """
    window = bars[-96:] if len(bars) > 96 else bars
    if len(window) < 24:
        return None

    px = float(window[-1]["close"])
    atr = _calc_atr(window, 14)
    min_swing = max(px * 0.0045, atr * 1.35)
    pivots = _extract_pivots(window, left=3, right=2)
    if len(pivots) < 3:
        return None

    n_bars = len(window)
    # 最后一个拐点不能太远（必须仍是当前活跃结构）
    if n_bars - 1 - pivots[-1]["idx"] > 28:
        return None

    # 1) 头肩底 (L1, H1, L2[head], H2, L3) & 头肩顶 (H1, L1, H2[head], L2, H3)
    if len(pivots) >= 5:
        p5 = pivots[-5:]
        kinds = "".join(p["kind"] for p in p5)
        if kinds == "LHLHL":
            l1, h1, l2, h2, l3 = p5
            sh_diff = abs(l1["price"] - l3["price"]) / max(l1["price"], 1e-9)
            neck = (h1["price"] + h2["price"]) / 2.0
            head_depth = min(l1["price"], l3["price"]) - l2["price"]
            neck_height = neck - max(l1["price"], l3["price"])
            if (
                l2["price"] < l1["price"]
                and l2["price"] < l3["price"]
                and head_depth >= min_swing * 0.5
                and neck_height >= min_swing * 0.7
                and sh_diff <= 0.012
                and px >= l3["price"] * 0.995
            ):
                return {
                    "type": "inverse_hs",
                    "name": "头肩底",
                    "bias": "bullish",
                    "neckline": _round_px(neck),
                    "description": f"左肩 {_round_px(l1['price'])} / 头部 {_round_px(l2['price'])} / 右肩 {_round_px(l3['price'])}，颈线 {_round_px(neck)}",
                    "points": [
                        {"time": l1["time"], "price": _round_px(l1["price"]), "label": "左肩", "pos": "belowBar"},
                        {"time": l2["time"], "price": _round_px(l2["price"]), "label": "头部", "pos": "belowBar"},
                        {"time": h2["time"], "price": _round_px(h2["price"]), "label": "颈线", "pos": "aboveBar"},
                        {"time": l3["time"], "price": _round_px(l3["price"]), "label": "右肩", "pos": "belowBar"},
                    ],
                }
        elif kinds == "HLHLH":
            h1, l1, h2, l2, h3 = p5
            sh_diff = abs(h1["price"] - h3["price"]) / max(h1["price"], 1e-9)
            neck = (l1["price"] + l2["price"]) / 2.0
            head_height = h2["price"] - max(h1["price"], h3["price"])
            neck_depth = min(h1["price"], h3["price"]) - neck
            if (
                h2["price"] > h1["price"]
                and h2["price"] > h3["price"]
                and head_height >= min_swing * 0.5
                and neck_depth >= min_swing * 0.7
                and sh_diff <= 0.012
                and px <= h3["price"] * 1.005
            ):
                return {
                    "type": "head_and_shoulders",
                    "name": "头肩顶",
                    "bias": "bearish",
                    "neckline": _round_px(neck),
                    "description": f"左肩 {_round_px(h1['price'])} / 头部 {_round_px(h2['price'])} / 右肩 {_round_px(h3['price'])}，颈线 {_round_px(neck)}",
                    "points": [
                        {"time": h1["time"], "price": _round_px(h1["price"]), "label": "左肩", "pos": "aboveBar"},
                        {"time": h2["time"], "price": _round_px(h2["price"]), "label": "头部", "pos": "aboveBar"},
                        {"time": l2["time"], "price": _round_px(l2["price"]), "label": "颈线", "pos": "belowBar"},
                        {"time": h3["time"], "price": _round_px(h3["price"]), "label": "右肩", "pos": "aboveBar"},
                    ],
                }

    # 2) W 底 / 双底 (L1, H1, L2) 与 M 顶 / 双顶 (H1, L1, H2)
    for tail in (pivots[-3:], pivots[-4:-1] if len(pivots) >= 4 else []):
        if len(tail) != 3:
            continue
        k3 = "".join(p["kind"] for p in tail)
        if k3 == "LHL":
            l1, h1, l2 = tail
            diff_pct = abs(l1["price"] - l2["price"]) / max(l1["price"], 1e-9)
            bounce = h1["price"] - max(l1["price"], l2["price"])
            if diff_pct <= 0.0085 and bounce >= min_swing and (l2["idx"] - l1["idx"]) >= 5 and px >= min(l1["price"], l2["price"]):
                return {
                    "type": "double_bottom",
                    "name": "W 底 / 双底",
                    "bias": "bullish",
                    "neckline": _round_px(h1["price"]),
                    "description": f"双底 {_round_px(l1['price'])} / {_round_px(l2['price'])}，颈线 {_round_px(h1['price'])}",
                    "points": [
                        {"time": l1["time"], "price": _round_px(l1["price"]), "label": "底1", "pos": "belowBar"},
                        {"time": h1["time"], "price": _round_px(h1["price"]), "label": "颈线", "pos": "aboveBar"},
                        {"time": l2["time"], "price": _round_px(l2["price"]), "label": "底2", "pos": "belowBar"},
                    ],
                }
        elif k3 == "HLH":
            h1, l1, h2 = tail
            diff_pct = abs(h1["price"] - h2["price"]) / max(h1["price"], 1e-9)
            drop = min(h1["price"], h2["price"]) - l1["price"]
            if diff_pct <= 0.0085 and drop >= min_swing and (h2["idx"] - h1["idx"]) >= 5 and px <= max(h1["price"], h2["price"]):
                return {
                    "type": "double_top",
                    "name": "M 顶 / 双顶",
                    "bias": "bearish",
                    "neckline": _round_px(l1["price"]),
                    "description": f"双顶 {_round_px(h1['price'])} / {_round_px(h2['price'])}，颈线 {_round_px(l1['price'])}",
                    "points": [
                        {"time": h1["time"], "price": _round_px(h1["price"]), "label": "顶1", "pos": "aboveBar"},
                        {"time": l1["time"], "price": _round_px(l1["price"]), "label": "颈线", "pos": "belowBar"},
                        {"time": h2["time"], "price": _round_px(h2["price"]), "label": "顶2", "pos": "aboveBar"},
                    ],
                }

    # 3) N 字形多头 (L1 -> H1 -> L2 > L1，且现价反弹向上接近/突破 H1) 或 N 字形空头 (H1 -> L1 -> H2 < H1)
    p3 = pivots[-3:]
    k3 = "".join(p["kind"] for p in p3)
    if k3 == "LHL":
        l1, h1, l2 = p3
        leg1 = h1["price"] - l1["price"]
        retrace = (h1["price"] - l2["price"]) / max(leg1, 1e-9)
        if leg1 >= min_swing and 0.25 <= retrace <= 0.78 and l2["price"] > l1["price"] and px > l2["price"] + (h1["price"] - l2["price"]) * 0.35:
            return {
                "type": "n_bullish",
                "name": "N 字形多头",
                "bias": "bullish",
                "neckline": _round_px(h1["price"]),
                "description": f"起涨 {_round_px(l1['price'])} → 冲高 {_round_px(h1['price'])} → 回踩抬高底 {_round_px(l2['price'])}",
                "points": [
                    {"time": l1["time"], "price": _round_px(l1["price"]), "label": "N起", "pos": "belowBar"},
                    {"time": h1["time"], "price": _round_px(h1["price"]), "label": "N高", "pos": "aboveBar"},
                    {"time": l2["time"], "price": _round_px(l2["price"]), "label": "N回踩", "pos": "belowBar"},
                ],
            }
    elif k3 == "HLH":
        h1, l1, h2 = p3
        leg1 = h1["price"] - l1["price"]
        retrace = (h2["price"] - l1["price"]) / max(leg1, 1e-9)
        if leg1 >= min_swing and 0.25 <= retrace <= 0.78 and h2["price"] < h1["price"] and px < h2["price"] - (h2["price"] - l1["price"]) * 0.35:
            return {
                "type": "n_bearish",
                "name": "N 字形空头",
                "bias": "bearish",
                "neckline": _round_px(l1["price"]),
                "description": f"起跌 {_round_px(h1['price'])} → 下探 {_round_px(l1['price'])} → 反抽低高 {_round_px(h2['price'])}",
                "points": [
                    {"time": h1["time"], "price": _round_px(h1["price"]), "label": "N起", "pos": "aboveBar"},
                    {"time": l1["time"], "price": _round_px(l1["price"]), "label": "N低", "pos": "belowBar"},
                    {"time": h2["time"], "price": _round_px(h2["price"]), "label": "N反抽", "pos": "aboveBar"},
                ],
            }

    return None


def _build_trade_plan(
    *,
    px: float,
    tf_4h: dict[str, Any],
    tf_15m: dict[str, Any],
    tf_5m: dict[str, Any],
    bars_15m: list[dict[str, Any]],
    bars_5m: list[dict[str, Any]],
    side: str = "auto",
) -> dict[str, Any] | None:
    """结合 4H 方向 + 15m/5m 均线与形态结构，生成紧止损（~0.8%-1.5%）与 1.5R/2.5R 止盈计划。"""
    if px <= 0 or not bars_15m:
        return None

    pat15 = tf_15m.get("pattern")
    pat5 = tf_5m.get("pattern")
    ema15 = tf_15m.get("emas") or {}
    ema5 = tf_5m.get("emas") or {}
    ema4h = tf_4h.get("emas") or {}
    atr15 = float(tf_15m.get("atr") or 0.0) or px * 0.003

    # 决定方向
    chosen = side.lower().strip()
    if chosen not in ("long", "short"):
        score = 0
        if tf_4h.get("bias") == "bullish":
            score += 2
        elif tf_4h.get("bias") == "bearish":
            score -= 2
        if ema15.get("ema20") and ema15.get("ema50"):
            score += 1 if ema15["ema20"] >= ema15["ema50"] else -1
        if pat15:
            score += 2 if pat15["bias"] == "bullish" else -2
        elif pat5:
            score += 1 if pat5["bias"] == "bullish" else -1
        chosen = "long" if score >= 0 else "short"

    recent_6h = bars_15m[-24:] if len(bars_15m) >= 24 else bars_15m
    recent_24h = bars_15m[-96:] if len(bars_15m) >= 96 else bars_15m
    lo6 = min(float(b["low"]) for b in recent_6h)
    hi6 = max(float(b["high"]) for b in recent_6h)
    lo24 = min(float(b["low"]) for b in recent_24h)
    hi24 = max(float(b["high"]) for b in recent_24h)

    e15_20 = ema15.get("ema20") or px
    e15_50 = ema15.get("ema50") or px
    e15_200 = ema15.get("ema200")
    e5_20 = ema5.get("ema20") or px

    # 按波动率自适应止损上下限（默认贴合交易员 0.7%–1.5% 日内/短波段习惯）
    min_sl_pct = max(0.0055, min(0.012, (atr15 / px) * 2.2))
    max_sl_pct = max(0.014, min(0.025, (atr15 / px) * 5.2))

    if chosen == "long":
        # Entry：优先回踩 15m EMA20 / 5m EMA20 附近，若形态看涨则参考颈线/现价
        anchor_e = e15_20 if (0.985 * px <= e15_20 <= px * 1.003) else (e5_20 if 0.99 * px <= e5_20 <= px * 1.003 else px)
        entry_low = min(anchor_e, px)
        entry_high = max(anchor_e, px)
        if (entry_high - entry_low) / px < 0.002:
            entry_low = anchor_e * 0.9985
            entry_high = anchor_e * 1.0015
        entry_mid = (entry_low + entry_high) / 2.0

        # SL：寻找 Entry 下方最近的强结构位（近 6h 低点 / 15m EMA200 / 15m EMA50）
        sl_candidates: list[tuple[float, str]] = []
        if lo6 < entry_mid:
            sl_candidates.append((lo6 - atr15 * 0.25, f"近 6h 低点 {_round_px(lo6)} 下方"))
        if e15_200 and e15_200 < entry_mid:
            sl_candidates.append((e15_200 - atr15 * 0.35, f"15m EMA200 ({_round_px(e15_200)}) 下方"))
        if e15_50 < entry_mid:
            sl_candidates.append((e15_50 - atr15 * 0.6, f"15m EMA50 ({_round_px(e15_50)}) 下方"))

        sl_val = entry_mid * (1.0 - max(0.009, min_sl_pct))
        sl_why = f"按 {round(max(0.009, min_sl_pct)*100, 1)}% 波动缓冲定损"
        # 选落在 [min_sl_pct, max_sl_pct] 内的结构止损位
        for cand_px, cand_lbl in sl_candidates:
            dist = (entry_mid - cand_px) / entry_mid
            if min_sl_pct <= dist <= max_sl_pct:
                sl_val = cand_px
                sl_why = f"置于{cand_lbl}，跌破说明 15m 多头结构失效"
                break

        risk = max(entry_mid - sl_val, entry_mid * 0.004)
        # TP1 / TP2：锚定 24h 前高 / 4H EMA100 / 4H 区间高点，确保 >= 1.5R & 2.4R
        tp1_min = entry_mid + risk * 1.5
        tp2_min = entry_mid + risk * 2.4
        tp1_val = tp1_min
        tp1_lbl = f"1.5R 短线止盈位"
        tp2_val = tp2_min
        tp2_lbl = f"2.4R 延伸目标位"

        up_magnets: list[tuple[float, str]] = []
        if hi24 > entry_mid + risk * 1.1:
            up_magnets.append((hi24, f"近 24h 前高 {_round_px(hi24)}"))
        for k_nm, k_lbl in (("ema100", "4H EMA100"), ("ema200", "4H EMA200")):
            mv = ema4h.get(k_nm)
            if mv and mv > entry_mid + risk * 1.1:
                up_magnets.append((mv, f"{k_lbl} ({_round_px(mv)})"))
        if tf_4h.get("rangeHigh") and tf_4h["rangeHigh"] > entry_mid + risk * 1.2:
            up_magnets.append((float(tf_4h["rangeHigh"]), f"4H 中级高点 {tf_4h['rangeHigh']}"))
        up_magnets.sort(key=lambda x: x[0])

        for m_px, m_lbl in up_magnets:
            r_mult = (m_px - entry_mid) / risk
            if 1.25 <= r_mult <= 2.1 and tp1_val == tp1_min:
                tp1_val, tp1_lbl = m_px, m_lbl
            elif 2.0 <= r_mult <= 3.5 and m_px > tp1_val * 1.003:
                tp2_val, tp2_lbl = m_px, m_lbl
                break
        if tp2_val <= tp1_val * 1.003:
            tp2_val = entry_mid + max(risk * 2.4, (tp1_val - entry_mid) * 1.55)
            tp2_lbl = "2.4R 目标扩展位"

        entry_why = (
            f"依托 15m 形态「{pat15['name']}」及 EMA20 ({_round_px(e15_20)}) 回踩区接多"
            if (pat15 and pat15["bias"] == "bullish")
            else f"顺 4H/15m 偏多结构，在 15m EMA20 ({_round_px(e15_20)}) / 现价附近分批接多"
        )
        sl_pct = round((sl_val / entry_mid - 1.0) * 100.0, 2)
        tp1_pct = round((tp1_val / entry_mid - 1.0) * 100.0, 2)
        tp2_pct = round((tp2_val / entry_mid - 1.0) * 100.0, 2)
        rr1 = round((tp1_val - entry_mid) / risk, 2)
        rr2 = round((tp2_val - entry_mid) / risk, 2)
    else:
        anchor_e = e15_20 if (px * 0.997 <= e15_20 <= px * 1.015) else (e5_20 if px * 0.997 <= e5_20 <= px * 1.01 else px)
        entry_low = min(anchor_e, px)
        entry_high = max(anchor_e, px)
        if (entry_high - entry_low) / px < 0.002:
            entry_low = anchor_e * 0.9985
            entry_high = anchor_e * 1.0015
        entry_mid = (entry_low + entry_high) / 2.0

        sl_candidates = []
        if hi6 > entry_mid:
            sl_candidates.append((hi6 + atr15 * 0.25, f"近 6h 高点 {_round_px(hi6)} 上方"))
        if e15_200 and e15_200 > entry_mid:
            sl_candidates.append((e15_200 + atr15 * 0.35, f"15m EMA200 ({_round_px(e15_200)}) 上方"))
        if e15_50 > entry_mid:
            sl_candidates.append((e15_50 + atr15 * 0.6, f"15m EMA50 ({_round_px(e15_50)}) 上方"))

        sl_val = entry_mid * (1.0 + max(0.009, min_sl_pct))
        sl_why = f"按 {round(max(0.009, min_sl_pct)*100, 1)}% 波动缓冲定损"
        for cand_px, cand_lbl in sl_candidates:
            dist = (cand_px - entry_mid) / entry_mid
            if min_sl_pct <= dist <= max_sl_pct:
                sl_val = cand_px
                sl_why = f"置于{cand_lbl}，突破说明 15m 空头结构失效"
                break

        risk = max(sl_val - entry_mid, entry_mid * 0.004)
        tp1_min = entry_mid - risk * 1.5
        tp2_min = entry_mid - risk * 2.4
        tp1_val, tp1_lbl = tp1_min, "1.5R 短线止盈位"
        tp2_val, tp2_lbl = tp2_min, "2.4R 延伸目标位"

        dn_magnets: list[tuple[float, str]] = []
        if lo24 < entry_mid - risk * 1.1:
            dn_magnets.append((lo24, f"近 24h 前低 {_round_px(lo24)}"))
        for k_nm, k_lbl in (("ema50", "4H EMA50"), ("ema100", "4H EMA100")):
            mv = ema4h.get(k_nm)
            if mv and mv < entry_mid - risk * 1.1:
                dn_magnets.append((mv, f"{k_lbl} ({_round_px(mv)})"))
        if tf_4h.get("rangeLow") and tf_4h["rangeLow"] < entry_mid - risk * 1.2:
            dn_magnets.append((float(tf_4h["rangeLow"]), f"4H 中级低点 {tf_4h['rangeLow']}"))
        dn_magnets.sort(key=lambda x: x[0], reverse=True)

        for m_px, m_lbl in dn_magnets:
            r_mult = (entry_mid - m_px) / risk
            if 1.25 <= r_mult <= 2.1 and tp1_val == tp1_min:
                tp1_val, tp1_lbl = m_px, m_lbl
            elif 2.0 <= r_mult <= 3.5 and m_px < tp1_val * 0.997:
                tp2_val, tp2_lbl = m_px, m_lbl
                break
        if tp2_val >= tp1_val * 0.997:
            tp2_val = entry_mid - max(risk * 2.4, (entry_mid - tp1_val) * 1.55)
            tp2_lbl = "2.4R 目标扩展位"

        entry_why = (
            f"依托 15m 形态「{pat15['name']}」及 EMA20 ({_round_px(e15_20)}) 反抽区试空"
            if (pat15 and pat15["bias"] == "bearish")
            else f"顺 4H/15m 偏空压力，在 15m EMA20 ({_round_px(e15_20)}) / 现价附近分批试空"
        )
        sl_pct = round((sl_val / entry_mid - 1.0) * 100.0, 2)
        tp1_pct = round((tp1_val / entry_mid - 1.0) * 100.0, 2)
        tp2_pct = round((tp2_val / entry_mid - 1.0) * 100.0, 2)
        rr1 = round((entry_mid - tp1_val) / risk, 2)
        rr2 = round((entry_mid - tp2_val) / risk, 2)

    return {
        "side": chosen,
        "sideLabel": "做多计划" if chosen == "long" else "做空计划",
        "entry": _round_px(entry_mid),
        "entryLow": _round_px(entry_low),
        "entryHigh": _round_px(entry_high),
        "sl": _round_px(sl_val),
        "slPct": sl_pct,
        "tp1": _round_px(tp1_val),
        "tp1Pct": tp1_pct,
        "tp1Label": tp1_lbl,
        "tp2": _round_px(tp2_val),
        "tp2Pct": tp2_pct,
        "tp2Label": tp2_lbl,
        "rr1": rr1,
        "rr2": rr2,
        "blendedRR": round((rr1 + rr2) / 2.0, 2),
        "entryReason": entry_why,
        "slReason": sl_why,
        "tpReason": f"TP1 锚定 {tp1_lbl}（{tp1_pct:+.2f}% / {rr1}R），TP2 锚定 {tp2_lbl}（{tp2_pct:+.2f}% / {rr2}R）",
    }


def build_mtf_analysis(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    extended: bool = False,
    side: str = "auto",
) -> dict[str, Any]:
    """一次返回 1W / 4H / 15M / 5M 四个级别的 K 线、大/中级区间、形态与透明交易计划。"""
    sym, yahoo_sym, label = market.normalize_symbol(symbol)
    raw_frames: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}

    for iv in MTF_INTERVALS:
        try:
            data = market.get_candles(conn, sym, iv, force=False, extended=extended)
            raw_frames[iv] = data
        except market.MarketError as exc:
            errors[iv] = str(exc)
            raw_frames[iv] = {"symbol": sym, "label": label, "interval": iv, "candles": [], "lastPrice": None, "changePct": 0.0}

    bars_1wk = raw_frames["1wk"].get("candles") or []
    bars_4h = raw_frames["4h"].get("candles") or []
    bars_15m = raw_frames["15m"].get("candles") or []
    bars_5m = raw_frames["5m"].get("candles") or []

    # 周线（静态大背景 78 周）与 4H（对齐主屏可见局部箱体 68 根）分析
    a_1wk = _analyze_range_and_regime(bars_1wk, lookback=78, level_name="周线背景")
    if a_1wk.get("rangeLow") and bars_1wk:
        px_w = float(bars_1wk[-1]["close"])
        a_1wk["distLowPct"] = round((px_w - float(a_1wk["rangeLow"])) / px_w * 100.0, 1) if px_w > 0 else None
        a_1wk["distHighPct"] = round((float(a_1wk["rangeHigh"]) - px_w) / px_w * 100.0, 1) if px_w > 0 else None
    a_4h = _analyze_range_and_regime(bars_4h, lookback=signals.VISIBLE_RANGE_BARS, level_name="4H 局部箱体")
    a_15m = _analyze_range_and_regime(bars_15m, lookback=signals.VISIBLE_RANGE_BARS, level_name="15m 结构")
    a_5m = _analyze_range_and_regime(bars_5m, lookback=signals.VISIBLE_RANGE_BARS, level_name="5m 执行")

    a_15m["pattern"] = detect_classic_pattern(bars_15m)
    a_5m["pattern"] = detect_classic_pattern(bars_5m)

    # 长影线回收 + 关键位大实体吞没 + 抛物线减速 / MACD 背离（仅 4H & 15M，已收盘 K 线触发）
    wicks_4h = signals.detect_wick_rejections(
        bars_4h,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=signals.INTERVAL_SECONDS["4h"],
    )
    engulf_4h = signals.detect_engulfing_reversals(
        bars_4h,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=signals.INTERVAL_SECONDS["4h"],
    )
    fade_4h = signals.detect_momentum_fade(
        bars_4h,
        window_bars=signals.VISIBLE_RANGE_BARS,
        bar_seconds=signals.INTERVAL_SECONDS["4h"],
    )
    primary_4h = sorted([*(wicks_4h[-1:] or []), *(engulf_4h[-1:] or [])], key=lambda x: int(x["time"]), reverse=True)
    bias_4h_wick = primary_4h[0]["bias"] if primary_4h else (fade_4h["bias"] if fade_4h else None)
    wicks_15m = signals.detect_wick_rejections(
        bars_15m,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=8,
        min_pos_for_short=70.0,
        max_pos_for_long=30.0,
        bias_filter=bias_4h_wick,
        bar_seconds=signals.INTERVAL_SECONDS["15m"],
    )
    engulf_15m = signals.detect_engulfing_reversals(
        bars_15m,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=8,
        min_pos_for_short=70.0,
        max_pos_for_long=30.0,
        bias_filter=bias_4h_wick,
        bar_seconds=signals.INTERVAL_SECONDS["15m"],
    )
    fade_15m = signals.detect_momentum_fade(
        bars_15m,
        window_bars=signals.VISIBLE_RANGE_BARS,
        min_slope_1=0.035,
        bar_seconds=signals.INTERVAL_SECONDS["15m"],
    )

    a_4h["wicks"] = sorted([*wicks_4h[-3:], *engulf_4h[-2:]], key=lambda x: int(x["time"]))[-4:]
    a_4h["fade"] = fade_4h
    a_4h["wickBias"] = bias_4h_wick
    a_15m["wicks"] = sorted([*wicks_15m[-3:], *engulf_15m[-2:]], key=lambda x: int(x["time"]))[-4:]
    a_15m["fade"] = fade_15m

    # 若 4H 有明确的长影线定调且用户未手动指定多空，优先按 4H 长影线方向定调
    effective_side = side
    if side.lower().strip() not in ("long", "short") and wicks_4h:
        effective_side = wicks_4h[-1]["bias"]

    # 优先取 5m / 15m / 4h / 1wk 的最新价
    live_src = next((raw_frames[iv] for iv in ("5m", "15m", "4h", "1wk") if raw_frames[iv].get("candles")), raw_frames["4h"])
    last_px = float(live_src["candles"][-1]["close"]) if live_src.get("candles") else 0.0
    chg_pct = float(raw_frames["4h"].get("changePct") or live_src.get("changePct") or 0.0)

    plan_bars_15m = bars_15m if bars_15m else bars_4h
    plan = _build_trade_plan(
        px=last_px,
        tf_4h=a_4h,
        tf_15m=a_15m,
        tf_5m=a_5m,
        bars_15m=plan_bars_15m,
        bars_5m=bars_5m,
        side=effective_side,
    )

    frames_out: dict[str, Any] = {}
    meta_map = {
        "1wk": ("1W 周线", "静态大背景 · 宏观空间", a_1wk),
        "4h": ("4H 四小时", "局部箱体 · 定方向", a_4h),
        "15m": ("15M 十五分钟", "结构形态 · 影线扳机", a_15m),
        "5m": ("5M 五分钟", "精细结构 · 入场执行", a_5m),
    }
    for iv in MTF_INTERVALS:
        title, role, analysis = meta_map[iv]
        bars = raw_frames[iv].get("candles") or []
        lim = MTF_BAR_LIMITS[iv]
        clipped = bars[-lim:] if len(bars) > lim else bars
        macd_series = signals.compute_macd(bars)[-len(clipped):] if iv in ("4h", "15m") else []
        frames_out[iv] = {
            "interval": iv,
            "title": title,
            "role": role,
            "candles": clipped,
            "macd": macd_series,
            "analysis": analysis,
            "error": errors.get(iv),
        }

    return {
        "ok": True,
        "symbol": sym,
        "yahooSymbol": yahoo_sym,
        "label": label or raw_frames["4h"].get("label") or sym,
        "lastPrice": _round_px(last_px) if last_px else None,
        "changePct": chg_pct,
        "extended": extended,
        "plan": plan,
        "frames": frames_out,
    }
