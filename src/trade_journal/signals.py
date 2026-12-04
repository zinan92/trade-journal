"""交易信号雷达引擎（6 大核心资产：NDX / SPX / GOLD / SILVER / WTI / BTC）：
核心方法论（周线 Background × 4H 局部箱体定方向 × 15m 同向长影线精准扳机 × 抛物线斜率/MACD 背离）：
1. 周线 (1wk) = 静态背景（计算当前位置 % 及距大区间底/顶剩余空间 %）
2. 4H 局部箱体（默认对齐可见窗口 68 根 K 线）= 主战场 Range；
   在箱体上沿/双顶出现「非对称长上影线回收」→ 锁定偏空方向；下沿/双底出现「非对称长下影线回收」→ 锁定偏多方向；
   严格过滤上下影对称的无意义十字星。
3. 15m 同向回抽长影线 = 精准入场扳机（Sniper Entry）。
4. 动量衰减辅助：抛物线斜率减速（Slope Deceleration）+ MACD 顶/底背离。
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import market

CORE_SIGNAL_SYMBOLS = ("SPX", "DJI", "NDX", "GOLD", "SILVER", "WTI", "BTC", "ETH")
VISIBLE_RANGE_BARS = 68  # 与主屏 4H/15m 默认可视 K 线数完全对齐（所见即所算）
CN_TZ = ZoneInfo("Asia/Shanghai")
INTERVAL_SECONDS: dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
    "1wk": 604800,
}


def _ema_series(values: list[float], period: int) -> list[float]:
    if len(values) < period or period <= 0:
        return []
    k = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    out = [ema]
    for v in values[period:]:
        ema = v * k + ema * (1.0 - k)
        out.append(ema)
    return out


def compute_macd(bars: list[dict[str, Any]], fast: int = 12, slow: int = 26, sig: int = 9) -> list[dict[str, Any]]:
    """计算标准 MACD (12, 26, 9)，返回与 K 线时间戳对齐的序列。"""
    if len(bars) < slow + sig:
        return []
    closes = [float(b["close"]) for b in bars]
    ef = _ema_series(closes, fast)
    es = _ema_series(closes, slow)
    # 对齐尾部：ef 长度 len-fast+1，es 长度 len-slow+1
    offset = slow - fast
    dif_vals = [ef[i + offset] - es[i] for i in range(len(es))]
    dea_vals = _ema_series(dif_vals, sig)
    if not dea_vals:
        return []
    dea_offset = sig - 1
    out: list[dict[str, Any]] = []
    start_bar_idx = (slow - 1) + dea_offset
    for i, dea in enumerate(dea_vals):
        dif = dif_vals[i + dea_offset]
        hist = dif - dea
        out.append({
            "time": int(bars[start_bar_idx + i]["time"]),
            "dif": round(dif, 4),
            "dea": round(dea, 4),
            "hist": round(hist, 4),
        })
    return out


def _calc_atr(bars: list[dict[str, Any]], period: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    start = max(1, len(bars) - period)
    trs = []
    for i in range(start, len(bars)):
        h, l, pc = float(bars[i]["high"]), float(bars[i]["low"]), float(bars[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def _round_px(v: float) -> float:
    av = abs(v)
    if av >= 10:
        return round(v, 2)
    if av >= 1:
        return round(v, 3)
    return round(v, 4)


def compute_visible_range(bars: list[dict[str, Any]], window_bars: int = VISIBLE_RANGE_BARS) -> dict[str, Any]:
    """按默认可见窗口计算所见即所算的局部区间高低点与位置百分比。"""
    if not bars:
        return {"low": None, "high": None, "posPct": None, "distLowPct": None, "distHighPct": None, "windowBars": 0}
    win = bars[-window_bars:] if len(bars) > window_bars else bars
    lo_bar = min(win, key=lambda b: float(b["low"]))
    hi_bar = max(win, key=lambda b: float(b["high"]))
    lo = float(lo_bar["low"])
    hi = float(hi_bar["high"])
    px = float(win[-1]["close"])
    span = max(hi - lo, 1e-9)
    pos = max(0.0, min(100.0, round((px - lo) / span * 100.0, 1)))
    dist_lo = round((px - lo) / px * 100.0, 1) if px > 0 else 0.0
    dist_hi = round((hi - px) / px * 100.0, 1) if px > 0 else 0.0
    return {
        "low": _round_px(lo),
        "high": _round_px(hi),
        "lowTime": int(lo_bar["time"]),
        "highTime": int(hi_bar["time"]),
        "posPct": pos,
        "distLowPct": dist_lo,
        "distHighPct": dist_hi,
        "windowBars": len(win),
    }


def detect_wick_rejections(
    bars: list[dict[str, Any]],
    *,
    window_bars: int = VISIBLE_RANGE_BARS,
    recent_scan: int = 8,
    min_pos_for_short: float = 68.0,
    max_pos_for_long: float = 32.0,
    bias_filter: str | None = None,
    bar_seconds: int = 0,
    now_ts: int | None = None,
) -> list[dict[str, Any]]:
    """识别区间边缘或双顶/双底位置的有效「非对称长影线回收」。

    严格过滤对称十字星（要求主影线 >= 1.8x 对侧影线，且 >= 1.4x 实体、>= 42% 整根波幅）；
    若指定 bar_seconds > 0，则严格只对**已收盘 K 线**（bar_ts + bar_seconds <= now）触发新信号，
    未收盘的实时 K 线不触发确认信号，但仍用于实时检测既有信号是否已被突破失效。
    """
    if len(bars) < 16:
        return []
    win = bars[-window_bars:] if len(bars) > window_bars else bars
    rng = compute_visible_range(win, window_bars=len(win))
    lo, hi = float(rng["low"]), float(rng["high"])
    span = max(hi - lo, 1e-9)
    atr = _calc_atr(win, 14)
    cur_now = int(time.time()) if now_ts is None else int(now_ts)

    # 先找窗口内前段的主要摆动高点与低点（含局部次高/次低，支持低位小箱体内的双顶/双底识别）
    prior = win[:-recent_scan] if len(win) > recent_scan + 4 else win[:-2]
    prior_pivots = _local_extrema(prior, left=2, right=2)
    prior_highs = [p["price"] for p in prior_pivots if p["kind"] == "H"]
    prior_lows = [p["price"] for p in prior_pivots if p["kind"] == "L"]
    if prior:
        prior_highs.append(max(float(b["high"]) for b in prior))
        prior_lows.append(min(float(b["low"]) for b in prior))
    # 同时计算近 36 根活跃小箱体范围（避免被更早的大跌/大涨稀释小箱体高低位）
    local_win = win[-36:] if len(win) > 36 else win
    loc_lo = min(float(b["low"]) for b in local_win)
    loc_hi = max(float(b["high"]) for b in local_win)
    loc_span = max(loc_hi - loc_lo, 1e-9)

    found: list[dict[str, Any]] = []
    scan_start = max(1, len(win) - recent_scan)
    for idx in range(scan_start, len(win)):
        b = win[idx]
        if bar_seconds > 0 and int(b["time"]) + bar_seconds > cur_now:
            # 正在走、尚未收盘的 K 线绝不触发确认长影线信号
            continue
        o, h, l, c = float(b["open"]), float(b["high"]), float(b["low"]), float(b["close"])
        total = h - l
        if total < max(atr * 0.75, c * 0.0022):
            continue
        body = abs(c - o)
        upper = h - max(o, c)
        lower = min(o, c) - l
        eff_body = max(body, total * 0.08)
        after = win[idx + 1:]
        last_close = float(win[-1]["close"])

        # 1) 长上影线回收（看空：必须位于箱体上半区，且后续 K 线未突破该上影高点——一旦突破即立刻失效）
        if bias_filter in (None, "short"):
            hi_pos = max((h - lo) / span * 100.0, (h - loc_lo) / loc_span * 100.0)
            near_double_top = hi_pos >= 55.0 and any(ph > 0 and abs(h - ph) / ph <= 0.012 for ph in prior_highs)
            upper_broken = (
                last_close > h
                or any(float(ab["close"]) > h or float(ab["high"]) > h * 1.0015 for ab in after)
            )
            is_upper_wick = (
                not upper_broken
                and upper >= eff_body * 1.35
                and upper >= total * 0.42
                and upper >= max(lower, total * 0.05) * 1.8  # 严格踢掉上下对称十字星
                and c <= h - upper * 0.65
            )
            if is_upper_wick and (hi_pos >= min_pos_for_short or near_double_top):
                tag = "双顶长上影回收" if near_double_top else "区间上沿长上影回收"
                dt_cn = datetime.fromtimestamp(int(b["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
                found.append({
                    "kind": "upper_wick_reject",
                    "bias": "short",
                    "time": int(b["time"]),
                    "timeCn": dt_cn,
                    "high": _round_px(h),
                    "low": _round_px(l),
                    "close": _round_px(c),
                    "wickRatio": round(upper / total * 100.0, 0),
                    "rangePos": round(hi_pos, 1),
                    "doubleTest": near_double_top,
                    "label": tag,
                })

        # 2) 长下影线回收（看多：必须位于箱体下半区，且后续 K 线未跌破该下影低点——一旦跌破即立刻失效）
        if bias_filter in (None, "long"):
            lo_pos = min((l - lo) / span * 100.0, (l - loc_lo) / loc_span * 100.0)
            near_double_bottom = lo_pos <= 45.0 and any(pl > 0 and abs(l - pl) / pl <= 0.012 for pl in prior_lows)
            lower_broken = (
                last_close < l
                or any(float(ab["close"]) < l or float(ab["low"]) < l * 0.9985 for ab in after)
            )
            is_lower_wick = (
                not lower_broken
                and lower >= eff_body * 1.35
                and lower >= total * 0.42
                and lower >= max(upper, total * 0.05) * 1.8  # 严格踢掉对称十字星
                and c >= l + lower * 0.65
            )
            if is_lower_wick and (lo_pos <= max_pos_for_long or near_double_bottom):
                tag = "双底长下影回收" if near_double_bottom else "区间下沿长下影回收"
                dt_cn = datetime.fromtimestamp(int(b["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
                found.append({
                    "kind": "lower_wick_reject",
                    "bias": "long",
                    "time": int(b["time"]),
                    "timeCn": dt_cn,
                    "high": _round_px(h),
                    "low": _round_px(l),
                    "close": _round_px(c),
                    "wickRatio": round(lower / total * 100.0, 0),
                    "rangePos": round(lo_pos, 1),
                    "doubleTest": near_double_bottom,
                    "label": tag,
                })

    return found


def detect_engulfing_reversals(
    bars: list[dict[str, Any]],
    *,
    window_bars: int = VISIBLE_RANGE_BARS,
    recent_scan: int = 8,
    min_pos_for_short: float = 68.0,
    max_pos_for_long: float = 32.0,
    bias_filter: str | None = None,
    bar_seconds: int = 0,
    now_ts: int | None = None,
    min_atr_ratio: float = 0.90,
) -> list[dict[str, Any]]:
    """识别关键位置（箱体边缘 / 双顶双底）的大尺寸「看跌吞没 / 看涨吞没」。

    与单根长影线同源（补齐两根跨整点切片的反转回收）：
    1. 严格过滤中轴吞没：只在箱体边缘或双顶/双底附近触发；
    2. 严格过滤小振幅微型吞没：第 1 根需有明显同向实体（>= 0.35x ATR），
       第 2 根反向吞没柱波幅 >= 0.90x ATR、两根合振幅 >= 1.15x ATR、
       第 2 根实体 >= 52% 自身波幅且收盘真正吃过第 1 根开盘价；
    3. 严格只认已收盘 K 线；一旦后续实时价格打穿两根组合极值，信号立刻作废。
    """
    if len(bars) < 16:
        return []
    win = bars[-window_bars:] if len(bars) > window_bars else bars
    rng = compute_visible_range(win, window_bars=len(win))
    lo, hi = float(rng["low"]), float(rng["high"])
    span = max(hi - lo, 1e-9)
    atr = _calc_atr(win, 14)
    cur_now = int(time.time()) if now_ts is None else int(now_ts)

    prior = win[:-recent_scan] if len(win) > recent_scan + 4 else win[:-2]
    prior_pivots = _local_extrema(prior, left=2, right=2)
    prior_highs = [p["price"] for p in prior_pivots if p["kind"] == "H"]
    prior_lows = [p["price"] for p in prior_pivots if p["kind"] == "L"]
    if prior:
        prior_highs.append(max(float(b["high"]) for b in prior))
        prior_lows.append(min(float(b["low"]) for b in prior))

    local_win = win[-36:] if len(win) > 36 else win
    loc_lo = min(float(b["low"]) for b in local_win)
    loc_hi = max(float(b["high"]) for b in local_win)
    loc_span = max(loc_hi - loc_lo, 1e-9)

    found: list[dict[str, Any]] = []
    scan_start = max(2, len(win) - recent_scan)
    for idx in range(scan_start, len(win)):
        b1 = win[idx - 1]
        b2 = win[idx]
        if bar_seconds > 0 and int(b2["time"]) + bar_seconds > cur_now:
            continue

        o1, h1, l1, c1 = float(b1["open"]), float(b1["high"]), float(b1["low"]), float(b1["close"])
        o2, h2, l2, c2 = float(b2["open"]), float(b2["high"]), float(b2["low"]), float(b2["close"])
        body1 = abs(c1 - o1)
        body2 = abs(c2 - o2)
        total2 = h2 - l2
        hi2 = max(h1, h2)
        lo2 = min(l1, l2)
        comb_span = hi2 - lo2

        # 过滤小振幅碎片吞没（必须有明显的“冲上去再砸下来”或“砸下去再拉上去”体量，且反包柱 >= 0.9x ATR）
        if body1 < max(atr * 0.35, c1 * 0.0006):
            continue
        if total2 < max(atr * min_atr_ratio, c2 * 0.0012):
            continue
        if body2 < total2 * 0.52 or body2 < body1 * 1.05:
            continue

        after = win[idx + 1:]
        last_close = float(win[-1]["close"])
        atr_mult = round(total2 / max(atr, 1e-9), 2) if atr > 0 else 1.0

        # 1) 关键位看跌吞没（阳柱冲高 + 大阴柱实体反包吃掉前柱开盘价）
        if bias_filter in (None, "short") and c1 > o1 and c2 < o2:
            hi_pos = max((hi2 - lo) / span * 100.0, (hi2 - loc_lo) / loc_span * 100.0)
            near_double_top = hi_pos >= 55.0 and any(ph > 0 and abs(hi2 - ph) / ph <= 0.012 for ph in prior_highs)
            upper_broken = (
                last_close > hi2
                or any(float(ab["close"]) > hi2 or float(ab["high"]) > hi2 * 1.0015 for ab in after)
            )
            is_bear_engulf = (
                not upper_broken
                and c2 <= o1
                and max(o2, h2) >= c1 * 0.999
                and c2 <= l2 + total2 * 0.30
            )
            if is_bear_engulf and (hi_pos >= min_pos_for_short or near_double_top):
                tag = "双顶看跌吞没" if near_double_top else "区间上沿看跌吞没"
                dt_cn = datetime.fromtimestamp(int(b2["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
                found.append({
                    "kind": "bearish_engulfing",
                    "bias": "short",
                    "time": int(b2["time"]),
                    "timeCn": dt_cn,
                    "high": _round_px(hi2),
                    "low": _round_px(lo2),
                    "close": _round_px(c2),
                    "atrRatio": atr_mult,
                    "rangePos": round(hi_pos, 1),
                    "doubleTest": near_double_top,
                    "label": tag,
                })

        # 2) 关键位看涨吞没（阴柱急跌 + 大阳柱实体反包吃掉前柱开盘价）
        if bias_filter in (None, "long") and c1 < o1 and c2 > o2:
            lo_pos = min((lo2 - lo) / span * 100.0, (lo2 - loc_lo) / loc_span * 100.0)
            near_double_bottom = lo_pos <= 45.0 and any(pl > 0 and abs(lo2 - pl) / pl <= 0.012 for pl in prior_lows)
            lower_broken = (
                last_close < lo2
                or any(float(ab["close"]) < lo2 or float(ab["low"]) < lo2 * 0.9985 for ab in after)
            )
            is_bull_engulf = (
                not lower_broken
                and c2 >= o1
                and min(o2, l2) <= c1 * 1.001
                and c2 >= h2 - total2 * 0.30
            )
            if is_bull_engulf and (lo_pos <= max_pos_for_long or near_double_bottom):
                tag = "双底看涨吞没" if near_double_bottom else "区间下沿看涨吞没"
                dt_cn = datetime.fromtimestamp(int(b2["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
                found.append({
                    "kind": "bullish_engulfing",
                    "bias": "long",
                    "time": int(b2["time"]),
                    "timeCn": dt_cn,
                    "high": _round_px(hi2),
                    "low": _round_px(lo2),
                    "close": _round_px(c2),
                    "atrRatio": atr_mult,
                    "rangePos": round(lo_pos, 1),
                    "doubleTest": near_double_bottom,
                    "label": tag,
                })

    return found


def _local_extrema(bars: list[dict[str, Any]], left: int = 3, right: int = 2) -> list[dict[str, Any]]:
    n = len(bars)
    if n < left + right + 3:
        return []
    raw: list[dict[str, Any]] = []
    for i in range(left, n - right):
        hi, lo = float(bars[i]["high"]), float(bars[i]["low"])
        if all(hi >= float(bars[j]["high"]) for j in range(i - left, i + right + 1) if j != i):
            raw.append({"idx": i, "time": int(bars[i]["time"]), "price": hi, "kind": "H"})
        elif all(lo <= float(bars[j]["low"]) for j in range(i - left, i + right + 1) if j != i):
            raw.append({"idx": i, "time": int(bars[i]["time"]), "price": lo, "kind": "L"})
    out: list[dict[str, Any]] = []
    for p in raw:
        if not out:
            out.append(p)
        elif out[-1]["kind"] == p["kind"]:
            if (p["kind"] == "H" and p["price"] >= out[-1]["price"]) or (p["kind"] == "L" and p["price"] <= out[-1]["price"]):
                out[-1] = p
        else:
            out.append(p)
    return out


def detect_momentum_fade(
    bars: list[dict[str, Any]],
    *,
    window_bars: int = VISIBLE_RANGE_BARS,
    min_slope_1: float = 0.10,
    bar_seconds: int = 0,
    now_ts: int | None = None,
) -> dict[str, Any] | None:
    """检测「抛物线斜率减速（球体运动衰减）」与「MACD 顶/底背离」（多空双向）。无清晰信号则返回 None。"""
    if len(bars) < 40:
        return None
    win = bars[-window_bars:] if len(bars) > window_bars else bars
    rng = compute_visible_range(win, window_bars=len(win))
    pos = float(rng["posPct"] or 50.0)
    cur_now = int(time.time()) if now_ts is None else int(now_ts)
    closed_win = (
        [b for b in win if int(b["time"]) + bar_seconds <= cur_now]
        if bar_seconds > 0
        else win
    )
    pivots = _local_extrema(closed_win, left=3, right=2)
    last_close = float(win[-1]["close"])

    def _pivot_still_valid(pivot_idx: int, pivot_price: float, bias: str) -> bool:
        """若后续 K 线已强势突破该顶部（看空失效）或跌破该底部（看多失效），则背离/减速信号立即作废。"""
        after = win[pivot_idx + 1:]
        if bias == "short":
            if last_close > pivot_price:
                return False
            return not any(float(ab["close"]) > pivot_price * 1.0015 or float(ab["high"]) > pivot_price * 1.004 for ab in after)
        if last_close < pivot_price:
            return False
        return not any(float(ab["close"]) < pivot_price * 0.9985 or float(ab["low"]) < pivot_price * 0.996 for ab in after)

    # 1) 抛物线斜率衰减（比较最近两段同向推进的单位 K 线斜率）
    slope_sig: dict[str, Any] | None = None
    if len(pivots) >= 4:
        # 上涨减速顶：L1 -> H1 -> L2 -> H2 (H2 >= H1*0.996 且 slope2 <= slope1 * 0.60)
        highs = [p for p in pivots if p["kind"] == "H"]
        lows = [p for p in pivots if p["kind"] == "L"]
        if len(highs) >= 2 and len(lows) >= 2 and pos >= 62.0:
            h1, h2 = highs[-2], highs[-1]
            # 找 h1 前一个 L 和 h2 前一个 L
            l_before_h1 = next((p for p in reversed(pivots) if p["kind"] == "L" and p["idx"] < h1["idx"]), None)
            l_before_h2 = next((p for p in reversed(pivots) if p["kind"] == "L" and h1["idx"] < p["idx"] < h2["idx"]), None)
            if l_before_h1 and l_before_h2 and (len(win) - 1 - h2["idx"] <= 14) and _pivot_still_valid(h2["idx"], h2["price"], "short"):
                s1 = ((h1["price"] - l_before_h1["price"]) / max(l_before_h1["price"], 1e-9) * 100.0) / max(h1["idx"] - l_before_h1["idx"], 1)
                s2 = ((h2["price"] - l_before_h2["price"]) / max(l_before_h2["price"], 1e-9) * 100.0) / max(h2["idx"] - l_before_h2["idx"], 1)
                if h2["price"] >= h1["price"] * 0.996 and s1 > min_slope_1 and s2 > 0 and s2 <= s1 * 0.6:
                    slope_sig = {
                        "type": "slope_top_fade",
                        "bias": "short",
                        "time": h2["time"],
                        "price": _round_px(h2["price"]),
                        "label": "↘ 抛物线减速顶",
                        "detail": f"上涨斜率衰减 {s1:.2f}%/bar → {s2:.2f}%/bar（新高动能衰竭）",
                    }
        if not slope_sig and len(lows) >= 2 and len(highs) >= 2 and pos <= 38.0:
            l1, l2 = lows[-2], lows[-1]
            h_before_l1 = next((p for p in reversed(pivots) if p["kind"] == "H" and p["idx"] < l1["idx"]), None)
            h_before_l2 = next((p for p in reversed(pivots) if p["kind"] == "H" and l1["idx"] < p["idx"] < l2["idx"]), None)
            if h_before_l1 and h_before_l2 and (len(win) - 1 - l2["idx"] <= 14) and _pivot_still_valid(l2["idx"], l2["price"], "long"):
                s1 = ((h_before_l1["price"] - l1["price"]) / max(h_before_l1["price"], 1e-9) * 100.0) / max(l1["idx"] - h_before_l1["idx"], 1)
                s2 = ((h_before_l2["price"] - l2["price"]) / max(h_before_l2["price"], 1e-9) * 100.0) / max(l2["idx"] - h_before_l2["idx"], 1)
                if l2["price"] <= l1["price"] * 1.004 and s1 > min_slope_1 and s2 > 0 and s2 <= s1 * 0.6:
                    slope_sig = {
                        "type": "slope_bottom_curve",
                        "bias": "long",
                        "time": l2["time"],
                        "price": _round_px(l2["price"]),
                        "label": "⤴ 弧形减速底",
                        "detail": f"下跌斜率衰减 {s1:.2f}%/bar → {s2:.2f}%/bar（抛压衰竭）",
                    }

    # 2) MACD 顶/底背离
    macd_sig: dict[str, Any] | None = None
    macd_pts = compute_macd(bars)
    if macd_pts and len(pivots) >= 3:
        m_by_t = {p["time"]: p["dif"] for p in macd_pts}
        highs = [p for p in pivots if p["kind"] == "H" and p["time"] in m_by_t]
        lows = [p for p in pivots if p["kind"] == "L" and p["time"] in m_by_t]
        if len(highs) >= 2 and pos >= 62.0:
            h1, h2 = highs[-2], highs[-1]
            if (len(win) - 1 - h2["idx"] <= 14) and h2["price"] >= h1["price"] * 0.996 and _pivot_still_valid(h2["idx"], h2["price"], "short"):
                d1, d2 = m_by_t[h1["time"]], m_by_t[h2["time"]]
                if d1 > 0 and d2 < d1 * 0.82:
                    macd_sig = {
                        "type": "macd_bear_div",
                        "bias": "short",
                        "time": h2["time"],
                        "price": _round_px(h2["price"]),
                        "label": "↘ MACD 顶背离",
                        "detail": f"价格前高 {_round_px(h1['price'])} → {_round_px(h2['price'])}，MACD DIF {d1:.2f} → {d2:.2f} 走弱",
                    }
        if not macd_sig and len(lows) >= 2 and pos <= 38.0:
            l1, l2 = lows[-2], lows[-1]
            if (len(win) - 1 - l2["idx"] <= 14) and l2["price"] <= l1["price"] * 1.004 and _pivot_still_valid(l2["idx"], l2["price"], "long"):
                d1, d2 = m_by_t[l1["time"]], m_by_t[l2["time"]]
                if d1 < 0 and d2 > d1 * 0.82:
                    macd_sig = {
                        "type": "macd_bull_div",
                        "bias": "long",
                        "time": l2["time"],
                        "price": _round_px(l2["price"]),
                        "label": "⤴ MACD 底背离",
                        "detail": f"价格前低 {_round_px(l1['price'])} → {_round_px(l2['price'])}，MACD DIF {d1:.2f} → {d2:.2f} 抬升",
                    }

    if slope_sig and macd_sig and slope_sig["bias"] == macd_sig["bias"]:
        return {
            "type": "double_fade",
            "bias": slope_sig["bias"],
            "time": slope_sig["time"],
            "price": slope_sig["price"],
            "label": "↘ 减速顶+MACD背离" if slope_sig["bias"] == "short" else "⤴ 弧形底+MACD背离",
            "detail": f"{slope_sig['detail']}；{macd_sig['detail']}",
        }
    return slope_sig or macd_sig


def analyze_symbol_signals(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    extended: bool = False,
) -> dict[str, Any]:
    """对单个标的做完整的 周线背景 + 4H 长影线定调/减速背离 + 15m 同向扳机扫描。"""
    sym, _, label = market.normalize_symbol(symbol)
    try:
        d_1w = market.get_candles(conn, sym, "1wk", force=False, allow_network=False, extended=extended)
        bars_1w = d_1w.get("candles") or []
    except market.MarketError:
        bars_1w = []
    try:
        d_4h = market.get_candles(conn, sym, "4h", force=False, allow_network=False, extended=extended)
        bars_4h = d_4h.get("candles") or []
    except market.MarketError:
        bars_4h = []
    try:
        d_15m = market.get_candles(conn, sym, "15m", force=False, allow_network=False, extended=extended)
        bars_15m = d_15m.get("candles") or []
    except market.MarketError:
        bars_15m = []

    wk_bg = compute_visible_range(bars_1w, window_bars=78)
    r4h = compute_visible_range(bars_4h, window_bars=VISIBLE_RANGE_BARS)
    r15m = compute_visible_range(bars_15m, window_bars=VISIBLE_RANGE_BARS)

    wicks_4h = detect_wick_rejections(
        bars_4h,
        window_bars=VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=INTERVAL_SECONDS["4h"],
    )
    engulf_4h_raw = detect_engulfing_reversals(
        bars_4h,
        window_bars=VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=INTERVAL_SECONDS["4h"],
    )
    wick_4h_keys = {(w["time"], w["bias"]) for w in wicks_4h}
    engulf_4h = [e for e in engulf_4h_raw if (e["time"], e["bias"]) not in wick_4h_keys]

    fade_4h = detect_momentum_fade(
        bars_4h,
        window_bars=VISIBLE_RANGE_BARS,
        min_slope_1=0.10,
        bar_seconds=INTERVAL_SECONDS["4h"],
    )
    fade_15m = detect_momentum_fade(
        bars_15m,
        window_bars=VISIBLE_RANGE_BARS,
        min_slope_1=0.035,
        bar_seconds=INTERVAL_SECONDS["15m"],
    )

    # 由 4H 最新有效长影线、大尺寸吞没或减速背离定调方向（取最新触发者）
    active_4h_wick = wicks_4h[-1] if wicks_4h else None
    active_4h_engulf = engulf_4h[-1] if engulf_4h else None
    primary_4h_candidates = [x for x in (active_4h_wick, active_4h_engulf) if x]
    primary_4h_candidates.sort(key=lambda x: int(x["time"]), reverse=True)
    bias_4h = (
        primary_4h_candidates[0]["bias"]
        if primary_4h_candidates
        else (fade_4h["bias"] if fade_4h else None)
    )

    # 15m 入场扳机（只看 15m，不扫 5m 噪音）：长影线回收 + 关键位大尺寸吞没（>=0.9x ATR）
    wicks_15m = detect_wick_rejections(
        bars_15m,
        window_bars=VISIBLE_RANGE_BARS,
        recent_scan=6,
        min_pos_for_short=72.0,
        max_pos_for_long=28.0,
        bias_filter=bias_4h,
        bar_seconds=INTERVAL_SECONDS["15m"],
    )
    active_15m_wick = wicks_15m[-1] if wicks_15m else None

    engulf_15m_raw = detect_engulfing_reversals(
        bars_15m,
        window_bars=VISIBLE_RANGE_BARS,
        recent_scan=6,
        min_pos_for_short=72.0,
        max_pos_for_long=28.0,
        bias_filter=bias_4h,
        bar_seconds=INTERVAL_SECONDS["15m"],
    )
    wick_15m_keys = {(w["time"], w["bias"]) for w in wicks_15m}
    engulf_15m = [e for e in engulf_15m_raw if (e["time"], e["bias"]) not in wick_15m_keys]
    active_15m_engulf = engulf_15m[-1] if engulf_15m else None

    alerts: list[dict[str, Any]] = []
    if active_4h_wick:
        dir_txt = "偏空定调" if active_4h_wick["bias"] == "short" else "偏多定调"
        alerts.append({
            "id": f"{sym}:4h:{active_4h_wick['kind']}:{active_4h_wick['time']}",
            "symbol": sym,
            "label": label,
            "level": "4h",
            "priority": "high",
            "bias": active_4h_wick["bias"],
            "time": active_4h_wick["time"],
            "timeCn": active_4h_wick["timeCn"],
            "title": f"{sym} · 4H {active_4h_wick['label']}（{dir_txt}）",
            "body": (
                f"4H 局部区间 {r4h['low']}–{r4h['high']}（当前 {r4h['posPct']}%），"
                f"于 {active_4h_wick['timeCn']} 出现长影线（占 {int(active_4h_wick['wickRatio'])}%），"
                f"后续以{'做空' if active_4h_wick['bias']=='short' else '做多'}为主，等 15m 回抽扳机。"
            ),
            "badge": f"{'↘' if active_4h_wick['bias']=='short' else '⤴'} 4H长{'上' if active_4h_wick['bias']=='short' else '下'}影",
        })

    if active_4h_engulf:
        dir_txt = "偏空定调" if active_4h_engulf["bias"] == "short" else "偏多定调"
        alerts.append({
            "id": f"{sym}:4h:{active_4h_engulf['kind']}:{active_4h_engulf['time']}",
            "symbol": sym,
            "label": label,
            "level": "4h",
            "priority": "high",
            "bias": active_4h_engulf["bias"],
            "time": active_4h_engulf["time"],
            "timeCn": active_4h_engulf["timeCn"],
            "title": f"{sym} · 4H {active_4h_engulf['label']}（{dir_txt}）",
            "body": (
                f"4H 局部区间 {r4h['low']}–{r4h['high']}（当前 {r4h['posPct']}%），"
                f"于 {active_4h_engulf['timeCn']} 出现 {active_4h_engulf['atrRatio']}×ATR 大实体吞没反包，"
                f"后续以{'做空' if active_4h_engulf['bias']=='short' else '做多'}为主，等 15m 入场信号。"
            ),
            "badge": f"{'↘' if active_4h_engulf['bias']=='short' else '⤴'} 4H{'看跌' if active_4h_engulf['bias']=='short' else '看涨'}吞没",
        })

    if active_15m_wick:
        aligned = bias_4h == active_15m_wick["bias"]
        dir_txt = "精准做空点位" if active_15m_wick["bias"] == "short" else "精准做多点位"
        alerts.append({
            "id": f"{sym}:15m:{active_15m_wick['kind']}:{active_15m_wick['time']}",
            "symbol": sym,
            "label": label,
            "level": "15m",
            "priority": "sniper" if aligned else "medium",
            "bias": active_15m_wick["bias"],
            "time": active_15m_wick["time"],
            "timeCn": active_15m_wick["timeCn"],
            "title": f"{'🎯 ' if aligned else '🔔 '}{sym} · 15m {active_15m_wick['label']}（{dir_txt}）",
            "body": (
                f"{'与 4H 定调同向共振！' if aligned else ''}15m 于 {active_15m_wick['timeCn']} "
                f"在 {active_15m_wick['high'] if active_15m_wick['bias']=='short' else active_15m_wick['low']} 打出长影线回收，"
                f"现价 {active_15m_wick['close']}，止损可紧贴针尖设置。"
            ),
            "badge": f"🎯 15m{'空' if active_15m_wick['bias']=='short' else '多'}扳机" if aligned else f"15m长{'上' if active_15m_wick['bias']=='short' else '下'}影",
        })

    if active_15m_engulf:
        aligned = bias_4h == active_15m_engulf["bias"]
        dir_txt = "精准做空点位" if active_15m_engulf["bias"] == "short" else "精准做多点位"
        alerts.append({
            "id": f"{sym}:15m:{active_15m_engulf['kind']}:{active_15m_engulf['time']}",
            "symbol": sym,
            "label": label,
            "level": "15m",
            "priority": "sniper" if aligned else "medium",
            "bias": active_15m_engulf["bias"],
            "time": active_15m_engulf["time"],
            "timeCn": active_15m_engulf["timeCn"],
            "title": f"{'🎯 ' if aligned else '🔔 '}{sym} · 15m {active_15m_engulf['label']}（{dir_txt}）",
            "body": (
                f"{'与 4H 定调同向共振！' if aligned else ''}15m 于 {active_15m_engulf['timeCn']} "
                f"在关键位走出 {active_15m_engulf['atrRatio']}×ATR 吞没反包（极值 {active_15m_engulf['high'] if active_15m_engulf['bias']=='short' else active_15m_engulf['low']} → 收 {active_15m_engulf['close']}）。"
            ),
            "badge": f"🎯 15m{'空' if active_15m_engulf['bias']=='short' else '多'}吞没" if aligned else f"15m{'看跌' if active_15m_engulf['bias']=='short' else '看涨'}吞没",
        })

    if fade_4h:
        dt_cn = datetime.fromtimestamp(int(fade_4h["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        alerts.append({
            "id": f"{sym}:4h:{fade_4h['type']}:{fade_4h['time']}",
            "symbol": sym,
            "label": label,
            "level": "4h",
            "priority": "medium",
            "bias": fade_4h["bias"],
            "time": int(fade_4h["time"]),
            "timeCn": dt_cn,
            "title": f"{sym} · 4H {fade_4h['label']}",
            "body": fade_4h["detail"],
            "badge": fade_4h["label"],
        })

    if fade_15m and (bias_4h is None or fade_15m["bias"] == bias_4h):
        dt_cn = datetime.fromtimestamp(int(fade_15m["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        aligned_fade = bias_4h == fade_15m["bias"]
        alerts.append({
            "id": f"{sym}:15m:{fade_15m['type']}:{fade_15m['time']}",
            "symbol": sym,
            "label": label,
            "level": "15m",
            "priority": "high" if aligned_fade else "medium",
            "bias": fade_15m["bias"],
            "time": int(fade_15m["time"]),
            "timeCn": dt_cn,
            "title": f"{'🎯 ' if aligned_fade else ''}{sym} · 15m {fade_15m['label']}",
            "body": f"{'与 4H 定调同向！' if aligned_fade else ''}{fade_15m['detail']}",
            "badge": f"15m {fade_15m['label']}",
        })

    # 卡片精简角标（最多显示 1-2 个，平时无信号为 []）
    badges: list[dict[str, str]] = []
    if active_15m_wick and bias_4h == active_15m_wick["bias"]:
        badges.append({"text": f"🎯 15m{'空' if bias_4h=='short' else '多'}扳机", "tone": "bear" if bias_4h == "short" else "bull"})
    elif active_15m_engulf and bias_4h == active_15m_engulf["bias"]:
        badges.append({"text": f"🎯 15m{'空' if bias_4h=='short' else '多'}吞没", "tone": "bear" if bias_4h == "short" else "bull"})
    if active_4h_wick:
        badges.append({"text": f"{'↘' if active_4h_wick['bias']=='short' else '⤴'} 4H长{'上' if active_4h_wick['bias']=='short' else '下'}影", "tone": "bear" if active_4h_wick["bias"] == "short" else "bull"})
    if active_4h_engulf:
        badges.append({"text": f"{'↘' if active_4h_engulf['bias']=='short' else '⤴'} 4H{'看跌' if active_4h_engulf['bias']=='short' else '看涨'}吞没", "tone": "bear" if active_4h_engulf["bias"] == "short" else "bull"})
    if fade_4h:
        badges.append({"text": fade_4h["label"], "tone": "bear" if fade_4h["bias"] == "short" else "bull"})

    # 构造 2 列矩阵（4H 定方向 | 15M 入场点）的结构化摘要，空列留给前端显示 placeholder
    col4h: list[dict[str, Any]] = []
    if active_4h_wick:
        col4h.append({
            "id": f"{sym}:4h:{active_4h_wick['kind']}:{active_4h_wick['time']}",
            "time": int(active_4h_wick["time"]),
            "bias": active_4h_wick["bias"],
            "badge": f"{'↘' if active_4h_wick['bias']=='short' else '⤴'} {active_4h_wick['label']}",
            "timeCn": active_4h_wick["timeCn"],
            "detail": f"影线占 {int(active_4h_wick['wickRatio'])}% · 区间 {r4h['posPct']}%",
        })
    if active_4h_engulf:
        col4h.append({
            "id": f"{sym}:4h:{active_4h_engulf['kind']}:{active_4h_engulf['time']}",
            "time": int(active_4h_engulf["time"]),
            "bias": active_4h_engulf["bias"],
            "badge": f"{'↘' if active_4h_engulf['bias']=='short' else '⤴'} {active_4h_engulf['label']}",
            "timeCn": active_4h_engulf["timeCn"],
            "detail": f"{active_4h_engulf['atrRatio']}×ATR 反包 · 区间 {r4h['posPct']}%",
        })
    if fade_4h:
        dt_cn = datetime.fromtimestamp(int(fade_4h["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        col4h.append({
            "id": f"{sym}:4h:{fade_4h['type']}:{fade_4h['time']}",
            "time": int(fade_4h["time"]),
            "bias": fade_4h["bias"],
            "badge": fade_4h["label"],
            "timeCn": dt_cn,
            "detail": fade_4h["detail"],
        })
    col4h.sort(key=lambda x: int(x.get("time") or 0), reverse=True)

    col15m: list[dict[str, Any]] = []
    if active_15m_wick:
        aligned = bias_4h == active_15m_wick["bias"]
        col15m.append({
            "id": f"{sym}:15m:{active_15m_wick['kind']}:{active_15m_wick['time']}",
            "time": int(active_15m_wick["time"]),
            "bias": active_15m_wick["bias"],
            "aligned": aligned,
            "badge": f"{'🎯 ' if aligned else '🔔 '}{active_15m_wick['label']}",
            "timeCn": active_15m_wick["timeCn"],
            "detail": f"针尖 {active_15m_wick['high'] if active_15m_wick['bias']=='short' else active_15m_wick['low']} → {active_15m_wick['close']}",
        })
    if active_15m_engulf:
        aligned = bias_4h == active_15m_engulf["bias"]
        col15m.append({
            "id": f"{sym}:15m:{active_15m_engulf['kind']}:{active_15m_engulf['time']}",
            "time": int(active_15m_engulf["time"]),
            "bias": active_15m_engulf["bias"],
            "aligned": aligned,
            "badge": f"{'🎯 ' if aligned else '🔔 '}{active_15m_engulf['label']}",
            "timeCn": active_15m_engulf["timeCn"],
            "detail": f"{active_15m_engulf['atrRatio']}×ATR 反包 · 极值 {active_15m_engulf['high'] if active_15m_engulf['bias']=='short' else active_15m_engulf['low']} → {active_15m_engulf['close']}",
        })
    if fade_15m and (bias_4h is None or fade_15m["bias"] == bias_4h):
        dt_cn = datetime.fromtimestamp(int(fade_15m["time"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        aligned_fade = bias_4h == fade_15m["bias"]
        col15m.append({
            "id": f"{sym}:15m:{fade_15m['type']}:{fade_15m['time']}",
            "time": int(fade_15m["time"]),
            "bias": fade_15m["bias"],
            "aligned": aligned_fade,
            "badge": f"{'🎯 ' if aligned_fade else ''}{fade_15m['label']}",
            "timeCn": dt_cn,
            "detail": fade_15m["detail"],
        })
    col15m.sort(key=lambda x: (int(x.get("time") or 0), 1 if x.get("aligned") else 0), reverse=True)

    wait_hint = ""
    if col4h and not col15m:
        wait_hint = "等 15m 空信号…" if bias_4h == "short" else "等 15m 多信号…"
    elif not col4h and col15m:
        wait_hint = "暂无 4H 定调"

    return {
        "symbol": sym,
        "label": label,
        "wkBg": wk_bg,
        "range4h": r4h,
        "range15m": r15m,
        "bias4h": bias_4h,
        "wicks4h": wicks_4h,
        "wicks15m": wicks_15m,
        "engulf4h": engulf_4h,
        "engulf15m": engulf_15m,
        "fade4h": fade_4h,
        "fade15m": fade_15m,
        "col4h": col4h,
        "col15m": col15m,
        "waitHint": wait_hint,
        "badges": badges[:2],
        "alerts": alerts,
    }


def scan_core_signals(
    conn: sqlite3.Connection,
    *,
    symbols: tuple[str, ...] = CORE_SIGNAL_SYMBOLS,
    extra_symbols: list[tuple[str, str]] | None = None,
    extended: bool = False,
) -> dict[str, Any]:
    """扫描 8 大常驻宏观资产 + 可选全自选池动态 4H/15M 触发矩阵。

    规则：
    1. 常驻资产（8 大宏观）永远显示在顶部，无信号显示占位符。
    2. 其他自选资产（ETF / 9 大赛道个股）：
       - 无 4H 定调信号 → 隐藏，不进入矩阵；
       - 有 4H 定调信号但无 15M 信号 → 进入动态区，右侧留空等待 15M；
       - 4H 与 15M 同向对齐 → 橙色高亮置顶并触发共振提醒。
    """
    all_alerts: list[dict[str, Any]] = []
    per_symbol: dict[str, Any] = {}
    matrix: list[dict[str, Any]] = []
    seen_syms: set[str] = set()

    for sym in symbols:
        info = analyze_symbol_signals(conn, sym, extended=extended)
        seen_syms.add(info["symbol"])
        per_symbol[info["symbol"]] = info
        all_alerts.extend(info["alerts"])
        has_sniper = any(x.get("aligned") for x in (info["col15m"] or []))
        matrix.append({
            "symbol": info["symbol"],
            "label": info["label"],
            "group": "宏观",
            "pinned": True,
            "hasSniper": has_sniper,
            "bias4h": info["bias4h"],
            "pos4h": (info.get("range4h") or {}).get("posPct"),
            "wkPos": (info.get("wkBg") or {}).get("posPct"),
            "col4h": info["col4h"],
            "col15m": info["col15m"],
            "waitHint": info["waitHint"],
        })

    dynamic_rows: list[dict[str, Any]] = []
    if extra_symbols:
        for raw_sym, grp in extra_symbols:
            norm_sym, _, _ = market.normalize_symbol(raw_sym)
            if norm_sym in seen_syms:
                continue
            seen_syms.add(norm_sym)
            info = analyze_symbol_signals(conn, norm_sym, extended=extended)
            # 隐藏规则：非核心资产没有 4H 信号时不出现在矩阵里
            if not info["col4h"]:
                continue
            aligned_15m = [x for x in (info["col15m"] or []) if x.get("aligned")]
            has_sniper = len(aligned_15m) > 0
            per_symbol[info["symbol"]] = info
            if has_sniper:
                # 仅在 4H + 15M 同向共振时推入提醒列表（触发橙框与提示音）
                all_alerts.extend([a for a in info["alerts"] if a.get("level") == "15m" and a.get("bias") == info["bias4h"]])
            latest_t = max(
                [int(x.get("time") or 0) for x in (aligned_15m or info["col4h"])] or [0]
            )
            dynamic_rows.append({
                "symbol": info["symbol"],
                "label": info["label"],
                "group": grp,
                "pinned": False,
                "hasSniper": has_sniper,
                "bias4h": info["bias4h"],
                "pos4h": (info.get("range4h") or {}).get("posPct"),
                "wkPos": (info.get("wkBg") or {}).get("posPct"),
                "col4h": info["col4h"],
                "col15m": aligned_15m,
                "waitHint": info["waitHint"],
                "_sortTs": latest_t,
            })

        # 4H + 15M 同向共振（橙框）排在动态区最上面，其次按最新 4H 触发时间倒序
        dynamic_rows.sort(key=lambda r: (1 if r["hasSniper"] else 0, r["_sortTs"]), reverse=True)
        for r in dynamic_rows:
            r.pop("_sortTs", None)
        matrix.extend(dynamic_rows)

    # 严格按 K 线时间倒序排列（最新触发的永远在最上方）
    all_alerts.sort(key=lambda a: (int(a.get("time") or 0), 1 if a["priority"] == "sniper" else 0), reverse=True)

    now_dt = datetime.now(tz=CN_TZ)
    scanned_at = now_dt.isoformat(timespec="seconds")
    scanned_at_cn = now_dt.strftime("%H:%M:%S")

    # 读取 6 大核心品种最新缓存同步时间与最新 15m/5m K 线时间戳
    ph = ",".join("?" for _ in symbols)
    sync_row = conn.execute(
        f"SELECT MAX(fetched_at) AS latest FROM cache_meta WHERE symbol IN ({ph}) AND interval IN ('5m','15m','4h')",
        tuple(symbols),
    ).fetchone()
    latest_sync_at = (sync_row["latest"] if sync_row else None) or None
    if not latest_sync_at:
        any_row = conn.execute("SELECT MAX(fetched_at) AS latest FROM cache_meta").fetchone()
        latest_sync_at = (any_row["latest"] if any_row else None) or scanned_at

    sync_age_minutes: int | None = None
    latest_sync_cn = "--"
    if latest_sync_at:
        try:
            sync_dt = datetime.fromisoformat(latest_sync_at).astimezone(CN_TZ)
            latest_sync_cn = sync_dt.strftime("%H:%M")
            sync_age_minutes = max(0, int((now_dt - sync_dt).total_seconds() // 60))
        except Exception:
            latest_sync_cn = str(latest_sync_at)[11:16]

    bar15_row = conn.execute(
        f"SELECT MAX(ts) AS mx FROM candles WHERE symbol IN ({ph}) AND interval='15m'",
        tuple(symbols),
    ).fetchone()
    bar5_row = conn.execute(
        f"SELECT MAX(ts) AS mx FROM candles WHERE symbol IN ({ph}) AND interval='5m'",
        tuple(symbols),
    ).fetchone()
    latest_15m_cn = (
        datetime.fromtimestamp(int(bar15_row["mx"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        if bar15_row and bar15_row["mx"]
        else "--"
    )
    latest_5m_cn = (
        datetime.fromtimestamp(int(bar5_row["mx"]), tz=CN_TZ).strftime("%m-%d %H:%M")
        if bar5_row and bar5_row["mx"]
        else "--"
    )

    return {
        "ok": True,
        "symbols": list(symbols),
        "totalScanned": len(seen_syms),
        "dynamicCount": len(dynamic_rows),
        "scannedAt": scanned_at,
        "scannedAtCn": scanned_at_cn,
        "latestSyncAt": latest_sync_at,
        "latestSyncCn": latest_sync_cn,
        "syncAgeMinutes": sync_age_minutes,
        "latest15mBarCn": latest_15m_cn,
        "latest5mBarCn": latest_5m_cn,
        "checks": [
            "4H/15m 长影线回收",
            "4H/15m 关键位大实体吞没(≥0.9×ATR)",
            "抛物线顶(空)/弧形底(多)",
            "MACD 顶/底背离",
        ],
        "alerts": all_alerts,
        "matrix": matrix,
        "bySymbol": per_symbol,
    }
