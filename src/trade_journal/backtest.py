"""全资产历史策略回测引擎（Zero Look-Ahead · 纯价格行为 4H 定调 + 15M 长影线/吞没/背离）。

核心特性：
1. 覆盖全自选池 76 只标的：8 大宏观资产 + 11 只核心板块 ETF + 9 大细分赛道个股（3A–3I）。
2. 零前视逐根回放：严格仅使用已收盘 4H 与已收盘 15M K 线，与实盘全盘双列矩阵和每日复盘台账 100% 同源。
3. 真实仓位约束：
   - 同一点（同 15M 柱 + 同方向）多信号自动合并为 1 笔「双信号共振」仓位。
   - 单标的同一时间最多持有 1 笔在途仓位，持仓期间新信号记为重叠忽略，绝不虚增收益。
4. 支持三种方向对齐口径一键对比：
   - `matrix`（默认 · 实盘矩阵口径）：8 大宏观不逆 4H（允许 4H 空窗期纯 15M），ETF & 个股严格 4H+15M 同向共振。
   - `strict_4h`（全盘严格 4H + 15M 同向共振）：所有资产都必须先有 4H 定调方向再等 15M 同向信号。
   - `non_counter`（全盘不逆 4H）：所有资产只要不逆 4H 方向（4H 无信号或同向）即可触发。
"""
from __future__ import annotations

import csv
import io
import sqlite3
import time
from bisect import bisect_right
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any

from . import db, market, morning, signals

VALID_MODES = ("matrix", "strict_4h", "non_counter")
VALID_UNIVERSES = ("all", "macro", "etfs", "stocks")

_CACHE_MAX = 24
_RESULT_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()

GROUP_LABELS = {
    "macro": "8 大宏观资产",
    "etfs": "核心板块 ETF",
    "stocks": "9 大赛道个股",
}


def _date_bounds_ts(start_date: str, end_date: str) -> tuple[int, int]:
    y1, m1, d1 = [int(x) for x in start_date.split("-")]
    y2, m2, d2 = [int(x) for x in end_date.split("-")]
    s_dt = datetime(y1, m1, d1, 0, 0, tzinfo=db.CN)
    e_dt = datetime(y2, m2, d2, 0, 0, tzinfo=db.CN) + timedelta(days=1)
    return int(s_dt.timestamp()), int(e_dt.timestamp())


def resolve_default_window(days: int = 30) -> tuple[str, str]:
    """默认回测结束日为最近一个工作日（周一至周五），往前推 days 天。"""
    end_str = db.latest_trading_date_str()
    y, m, d = [int(x) for x in end_str.split("-")]
    end_dt = datetime(y, m, d, tzinfo=db.CN)
    span = max(3, min(60, int(days)))
    start_dt = end_dt - timedelta(days=span - 1)
    return start_dt.strftime("%Y-%m-%d"), end_str


def build_universe_items(universe: str = "all") -> list[dict[str, str]]:
    """从 MORNING_SECTIONS 构造有序、去重的全资产清单（带大类 group 与细分赛道 sector）。"""
    uni = universe if universe in VALID_UNIVERSES else "all"
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for sec in morning.MORNING_SECTIONS:
        sid = sec["id"]
        if sid == "indices":
            grp = "macro"
        elif sid == "etfs":
            grp = "etfs"
        else:
            grp = "stocks"
        if uni != "all" and grp != uni:
            continue
        sec_label = sec.get("shortTitle") or sec.get("title") or sid
        for it in sec.get("items") or []:
            sym = market.normalize_symbol(it["symbol"])[0]
            if sym in seen:
                continue
            seen.add(sym)
            out.append({
                "symbol": sym,
                "name": it.get("name") or sym,
                "group": grp,
                "groupLabel": GROUP_LABELS[grp],
                "sectorId": sid,
                "sectorLabel": sec_label,
            })
    return out


def _summarize_4h_closed(b4_slice: list[dict[str, Any]], now_ts: int) -> tuple[str | None, str]:
    """基于已收盘 4H 窗口计算定调方向与简洁形态。"""
    if len(b4_slice) < 20:
        return None, "—"
    w4 = signals.detect_wick_rejections(
        b4_slice,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=14400,
        now_ts=now_ts,
    )
    e4 = signals.detect_engulfing_reversals(
        b4_slice,
        window_bars=signals.VISIBLE_RANGE_BARS,
        recent_scan=12,
        bar_seconds=14400,
        now_ts=now_ts,
    )
    f4 = signals.detect_momentum_fade(
        b4_slice,
        window_bars=signals.VISIBLE_RANGE_BARS,
        min_slope_1=0.10,
        bar_seconds=14400,
        now_ts=now_ts,
    )
    p4 = sorted([*(w4[-1:] or []), *(e4[-1:] or [])], key=lambda x: int(x["time"]), reverse=True)
    bias4 = p4[0]["bias"] if p4 else (f4["bias"] if f4 else None)
    parts: list[str] = []
    if w4:
        parts.append(w4[-1]["label"])
    if e4 and (not w4 or e4[-1]["time"] != w4[-1]["time"]):
        parts.append(e4[-1]["label"])
    if f4:
        parts.append(f4["label"].replace("↘ ", "").replace("⤴ ", ""))
    return bias4, " + ".join(parts[:2]) if parts else "—"


def _backtest_single_symbol(
    conn: sqlite3.Connection,
    meta: dict[str, str],
    start_ts: int,
    end_ts: int,
    *,
    mode: str,
    tp_r: float,
    max_hold_bars: int,
    skip_btc_long: bool,
    extended: bool,
) -> tuple[list[dict[str, Any]], int]:
    """对单个标的在 [start_ts, end_ts) 内做零前视 15M 信号回测，返回 (executed_trades, ignored_count)。"""
    sym = meta["symbol"]
    grp = meta["group"]
    require_4h = mode == "strict_4h" or (mode == "matrix" and grp != "macro")

    try:
        d4 = market.get_candles(conn, sym, "4h", force=False, allow_network=False, extended=extended)
        b4 = d4.get("candles") or []
    except market.MarketError:
        b4 = []
    try:
        d15 = market.get_candles(conn, sym, "15m", force=False, allow_network=False, extended=extended)
        b15 = d15.get("candles") or []
    except market.MarketError:
        b15 = []

    if len(b15) < 45:
        return [], 0

    b4_times = [int(x["time"]) for x in b4]
    # 缓存 4H 定调：仅当新 4H K 线收盘时重算（约提速 16×，数学结果 100% 一致）
    cache_4h: dict[int, tuple[str | None, str]] = {}

    def _get_4h_state(close_ts: int) -> tuple[str | None, str]:
        # 只允许 time + 14400 <= close_ts 的已收盘 4H K 线参与计算
        cutoff = close_ts - 14400
        idx_closed = bisect_right(b4_times, cutoff)
        if idx_closed in cache_4h:
            return cache_4h[idx_closed]
        if idx_closed < 20:
            res = (None, "—")
        else:
            win_4h = b4[max(0, idx_closed - 160) : idx_closed]
            res = _summarize_4h_closed(win_4h, close_ts)
        cache_4h[idx_closed] = res
        return res

    # 二分定位回测起点，避免扫描区间外多余 K 线
    b15_times = [int(x["time"]) for x in b15]
    i_start = max(40, bisect_right(b15_times, start_ts - 1))
    i_end = bisect_right(b15_times, end_ts - 1)
    if i_start >= i_end:
        return [], 0

    seen_fade_keys: set[tuple[str, int]] = set()
    trades: list[dict[str, Any]] = []
    ignored_count = 0
    active_exit_ts = 0
    tp1_r = round(tp_r * 0.75, 2)

    for i in range(i_start, i_end):
        bar = b15[i]
        bar_ts = b15_times[i]
        close_ts = bar_ts + 900

        bias4, pat4 = _get_4h_state(close_ts)
        if require_4h and bias4 is None:
            continue

        # 滑动 160 根窗口即可完全覆盖 68 根箱体 + MACD(12,26,9) 预热，避免 O(N^2)
        sub15 = b15[max(0, i - 160) : i + 1]
        w15 = signals.detect_wick_rejections(
            sub15,
            window_bars=signals.VISIBLE_RANGE_BARS,
            recent_scan=1,
            min_pos_for_short=72.0,
            max_pos_for_long=28.0,
            bias_filter=bias4,
            bar_seconds=900,
            now_ts=close_ts,
        )
        e15 = signals.detect_engulfing_reversals(
            sub15,
            window_bars=signals.VISIBLE_RANGE_BARS,
            recent_scan=1,
            min_pos_for_short=72.0,
            max_pos_for_long=28.0,
            bias_filter=bias4,
            bar_seconds=900,
            now_ts=close_ts,
        )
        f15 = signals.detect_momentum_fade(
            sub15,
            window_bars=signals.VISIBLE_RANGE_BARS,
            min_slope_1=0.035,
            bar_seconds=900,
            now_ts=close_ts,
        )

        # 同一点多信号合并为 1 笔共振仓
        by_dir: dict[str, list[tuple[str, str, float, float]]] = {}
        for w in w15:
            by_dir.setdefault(w["bias"], []).append(("15M长影线", w["label"], float(w["high"]), float(w["low"])))
        for e in e15:
            by_dir.setdefault(e["bias"], []).append(("15M吞没", e["label"], float(e["high"]), float(e["low"])))
        if f15 and (bias4 is None or f15["bias"] == bias4):
            fk = (f15["bias"], int(f15["time"]))
            if fk not in seen_fade_keys:
                seen_fade_keys.add(fk)
                by_dir.setdefault(f15["bias"], []).append(("15M背离", f15["label"], float(bar["high"]), float(bar["low"])))

        if not by_dir:
            continue

        fut = b15[i + 1 : i + 1 + max_hold_bars]
        if not fut:
            continue

        for direction, items in by_dir.items():
            if require_4h and direction != bias4:
                continue
            if skip_btc_long and sym == "BTC" and direction == "long":
                continue

            # 单标的同一时间最多 1 笔在途仓位
            if close_ts < active_exit_ts:
                ignored_count += 1
                continue

            cats: list[str] = []
            lbls: list[str] = []
            for c_name, c_lbl, _, _ in items:
                if c_name not in cats:
                    cats.append(c_name)
                if c_lbl not in lbls:
                    lbls.append(c_lbl)
            sig_cat = "双信号共振" if len(cats) >= 2 else cats[0]
            pat15 = " + ".join(lbls)

            sh = max(it[2] for it in items)
            sl_ext = min(it[3] for it in items)
            entry = float(bar["close"])
            if entry <= 0:
                continue

            if direction == "short":
                raw_sl = sh * 1.0008
                risk = max(raw_sl - entry, entry * 0.0025)
                if risk > entry * 0.02:
                    risk = entry * 0.015
                sl_val = entry + risk
                tp1_px = entry - risk * tp1_r
                tp2_px = entry - risk * tp_r
                outcome = "flat"
                pnl_r = 0.0
                exit_px = float(fut[-1]["close"])
                exit_ts = int(fut[-1]["time"]) + 900
                for x in fut:
                    if float(x["high"]) >= sl_val:
                        if outcome == "flat":
                            outcome = "loss"
                            pnl_r = -1.0
                            exit_px = sl_val
                            exit_ts = int(x["time"]) + 900
                        break
                    if float(x["low"]) <= tp2_px:
                        outcome = "win"
                        pnl_r = tp_r
                        exit_px = tp2_px
                        exit_ts = int(x["time"]) + 900
                        break
                    if float(x["low"]) <= tp1_px and outcome == "flat":
                        outcome = "win"
                        pnl_r = tp1_r
                        exit_px = tp1_px
                        exit_ts = int(x["time"]) + 900
                pnl_pct = (entry - exit_px) / entry * 100.0
            else:
                raw_sl = sl_ext * 0.9992
                risk = max(entry - raw_sl, entry * 0.0025)
                if risk > entry * 0.02:
                    risk = entry * 0.015
                sl_val = entry - risk
                tp1_px = entry + risk * tp1_r
                tp2_px = entry + risk * tp_r
                outcome = "flat"
                pnl_r = 0.0
                exit_px = float(fut[-1]["close"])
                exit_ts = int(fut[-1]["time"]) + 900
                for x in fut:
                    if float(x["low"]) <= sl_val:
                        if outcome == "flat":
                            outcome = "loss"
                            pnl_r = -1.0
                            exit_px = sl_val
                            exit_ts = int(x["time"]) + 900
                        break
                    if float(x["high"]) >= tp2_px:
                        outcome = "win"
                        pnl_r = tp_r
                        exit_px = tp2_px
                        exit_ts = int(x["time"]) + 900
                        break
                    if float(x["high"]) >= tp1_px and outcome == "flat":
                        outcome = "win"
                        pnl_r = tp1_r
                        exit_px = tp1_px
                        exit_ts = int(x["time"]) + 900
                pnl_pct = (exit_px - entry) / entry * 100.0

            active_exit_ts = exit_ts
            close_dt = datetime.fromtimestamp(close_ts, tz=db.CN)
            exit_dt = datetime.fromtimestamp(exit_ts, tz=db.CN)
            trades.append({
                "trade_date": close_dt.strftime("%Y-%m-%d"),
                "close_ts": close_ts,
                "close_time_cn": close_dt.strftime("%m-%d %H:%M"),
                "exit_ts": exit_ts,
                "exit_time_cn": exit_dt.strftime("%m-%d %H:%M"),
                "symbol": sym,
                "name": meta["name"],
                "group": grp,
                "group_label": meta["groupLabel"],
                "sector_id": meta["sectorId"],
                "sector_label": meta["sectorLabel"],
                "direction": direction,
                "aligned_4h": 1 if (bias4 is not None and bias4 == direction) else 0,
                "pattern_4h": pat4,
                "signal_cat": sig_cat,
                "pattern_15m": pat15,
                "entry_price": round(entry, 4),
                "sl_price": round(sl_val, 4),
                "tp_price": round(tp2_px, 4),
                "risk_pct": round(risk / entry * 100.0, 2),
                "exit_price": round(exit_px, 4),
                "outcome": outcome,
                "pnl_r": round(pnl_r, 2),
                "pnl_pct": round(pnl_pct, 2),
            })

    return trades, ignored_count


def _agg_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    win = sum(1 for r in rows if r["outcome"] == "win")
    loss = sum(1 for r in rows if r["outcome"] == "loss")
    flat = total - win - loss
    decided = win + loss
    wr = round(win / decided * 100.0, 1) if decided else 0.0
    net_r = round(sum(float(r["pnl_r"]) for r in rows), 2)
    net_pct = round(sum(float(r["pnl_pct"]) for r in rows), 2)
    avg_r = round(net_r / total, 3) if total else 0.0
    gross_win_r = sum(float(r["pnl_r"]) for r in rows if float(r["pnl_r"]) > 0)
    gross_loss_r = abs(sum(float(r["pnl_r"]) for r in rows if float(r["pnl_r"]) < 0))
    pf = round(gross_win_r / gross_loss_r, 2) if gross_loss_r > 0 else (99.0 if gross_win_r > 0 else 0.0)
    return {
        "total": total,
        "win": win,
        "loss": loss,
        "flat": flat,
        "winRate": wr,
        "netR": net_r,
        "netPct": net_pct,
        "avgR": avg_r,
        "profitFactor": pf,
    }


def run_backtest(
    conn: sqlite3.Connection,
    *,
    start_date: str = "",
    end_date: str = "",
    days: int = 30,
    universe: str = "all",
    mode: str = "matrix",
    tp_r: float = 2.0,
    max_hold_bars: int = 24,
    skip_btc_long: bool = True,
    extended: bool = False,
    force: bool = False,
    include_all_trades: bool = False,
) -> dict[str, Any]:
    """执行全资产多周期零前视回测，返回汇总统计、净值曲线、大类/赛道/个股拆解与明细。"""
    t0 = time.perf_counter()
    def_start, def_end = resolve_default_window(days=days)
    s_date = start_date.strip() or def_start
    e_date = end_date.strip() or def_end
    if s_date > e_date:
        s_date, e_date = e_date, s_date

    clean_uni = universe if universe in VALID_UNIVERSES else "all"
    clean_mode = mode if mode in VALID_MODES else "matrix"
    clean_tp = max(1.0, min(5.0, round(float(tp_r), 2)))
    clean_hold = max(8, min(64, int(max_hold_bars)))
    clean_skip_btc = bool(skip_btc_long)
    clean_ext = bool(extended)

    # 缓存键纳入数据库最新 15m 时间戳，新行情同步后自动失效
    latest_row = conn.execute("SELECT MAX(ts) AS mx FROM candles WHERE interval='15m'").fetchone()
    latest_ts = int(latest_row["mx"] or 0) if latest_row else 0
    cache_key = (s_date, e_date, clean_uni, clean_mode, clean_tp, clean_hold, clean_skip_btc, clean_ext, latest_ts)

    if not force and cache_key in _RESULT_CACHE:
        cached = _RESULT_CACHE[cache_key]
        _RESULT_CACHE.move_to_end(cache_key)
        if include_all_trades:
            return cached
        out = {k: v for k, v in cached.items() if k != "allTrades"}
        return out

    start_ts, end_ts = _date_bounds_ts(s_date, e_date)
    items = build_universe_items(clean_uni)

    all_trades: list[dict[str, Any]] = []
    total_ignored = 0
    assets_with_data = 0
    by_asset_rows: dict[str, list[dict[str, Any]]] = {}

    for meta in items:
        sym = meta["symbol"]
        sym_trades, ign = _backtest_single_symbol(
            conn,
            meta,
            start_ts,
            end_ts,
            mode=clean_mode,
            tp_r=clean_tp,
            max_hold_bars=clean_hold,
            skip_btc_long=clean_skip_btc,
            extended=clean_ext,
        )
        total_ignored += ign
        by_asset_rows[sym] = sym_trades
        if sym_trades:
            assets_with_data += 1
            all_trades.extend(sym_trades)

    # 按入场时间升序计算精确净值曲线与最大回撤
    all_trades.sort(key=lambda r: (r["close_ts"], r["symbol"]))

    overall = _agg_bucket(all_trades)
    overall["ignoredCount"] = total_ignored

    # 计算按交易日净值曲线与最大回撤
    by_day_map: dict[str, list[dict[str, Any]]] = {}
    for tr in all_trades:
        by_day_map.setdefault(tr["trade_date"], []).append(tr)

    equity_curve: list[dict[str, Any]] = []
    cum_r = 0.0
    cum_pct = 0.0
    peak_r = 0.0
    max_dd_r = 0.0
    best_day: dict[str, Any] | None = None
    worst_day: dict[str, Any] | None = None

    for dstr in sorted(by_day_map.keys()):
        drows = by_day_map[dstr]
        d_r = round(sum(float(x["pnl_r"]) for x in drows), 2)
        d_pct = round(sum(float(x["pnl_pct"]) for x in drows), 2)
        d_w = sum(1 for x in drows if x["outcome"] == "win")
        d_l = sum(1 for x in drows if x["outcome"] == "loss")
        cum_r = round(cum_r + d_r, 2)
        cum_pct = round(cum_pct + d_pct, 2)
        if cum_r > peak_r:
            peak_r = cum_r
        dd = round(cum_r - peak_r, 2)  # <= 0
        if dd < max_dd_r:
            max_dd_r = dd
        pt = {
            "date": dstr,
            "trades": len(drows),
            "wins": d_w,
            "losses": d_l,
            "dayR": d_r,
            "cumR": cum_r,
            "dayPct": d_pct,
            "cumPct": cum_pct,
            "drawdownR": dd,
        }
        equity_curve.append(pt)
        if best_day is None or d_r > best_day["dayR"]:
            best_day = {"date": dstr, "dayR": d_r, "trades": len(drows)}
        if worst_day is None or d_r < worst_day["dayR"]:
            worst_day = {"date": dstr, "dayR": d_r, "trades": len(drows)}

    overall["maxDrawdownR"] = round(max_dd_r, 2)
    overall["bestDay"] = best_day
    overall["worstDay"] = worst_day
    overall["activeDays"] = len(equity_curve)

    # 多空分解
    by_direction = {
        "long": _agg_bucket([r for r in all_trades if r["direction"] == "long"]),
        "short": _agg_bucket([r for r in all_trades if r["direction"] == "short"]),
    }

    # 按三大类分解（宏观 / ETF / 个股）
    by_group = []
    for grp_key in ("macro", "etfs", "stocks"):
        grp_syms = [m for m in items if m["group"] == grp_key]
        if not grp_syms:
            continue
        grp_rows = [r for r in all_trades if r["group"] == grp_key]
        st = _agg_bucket(grp_rows)
        by_group.append({
            "group": grp_key,
            "label": GROUP_LABELS[grp_key],
            "symbolCount": len(grp_syms),
            **st,
        })

    # 按细分赛道分解（Step 1 / Step 2 / 3A–3I）
    by_sector = []
    for sec in morning.MORNING_SECTIONS:
        sid = sec["id"]
        sec_syms = [m for m in items if m["sectorId"] == sid]
        if not sec_syms:
            continue
        sec_rows = [r for r in all_trades if r["sector_id"] == sid]
        st = _agg_bucket(sec_rows)
        by_sector.append({
            "sectorId": sid,
            "label": sec.get("shortTitle") or sec.get("title") or sid,
            "group": sec_syms[0]["group"],
            "symbolCount": len(sec_syms),
            **st,
        })

    # 按信号形态分解
    cat_order = ("双信号共振", "15M长影线", "15M吞没", "15M背离")
    by_category = []
    for cat in cat_order:
        crows = [r for r in all_trades if r["signal_cat"] == cat]
        if crows:
            by_category.append({"category": cat, **_agg_bucket(crows)})

    # 按单个标的分解（全 76 标的排行）
    by_asset = []
    for meta in items:
        sym = meta["symbol"]
        arows = by_asset_rows.get(sym) or []
        st = _agg_bucket(arows)
        by_asset.append({
            "symbol": sym,
            "name": meta["name"],
            "group": meta["group"],
            "groupLabel": meta["groupLabel"],
            "sectorLabel": meta["sectorLabel"],
            **st,
        })
    by_asset.sort(key=lambda x: (x["netR"], x["total"]), reverse=True)

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    full_payload = {
        "ok": True,
        "meta": {
            "startDate": s_date,
            "endDate": e_date,
            "universe": clean_uni,
            "mode": clean_mode,
            "tpR": clean_tp,
            "maxHoldBars": clean_hold,
            "skipBtcLong": clean_skip_btc,
            "extended": clean_ext,
            "symbolCount": len(items),
            "activeSymbolCount": assets_with_data,
            "elapsedMs": elapsed_ms,
        },
        "overall": overall,
        "byDirection": by_direction,
        "byGroup": by_group,
        "bySector": by_sector,
        "byCategory": by_category,
        "byAsset": by_asset,
        "equityCurve": equity_curve,
        "recentTrades": list(reversed(all_trades))[:250],
        "allTrades": all_trades,
    }

    _RESULT_CACHE[cache_key] = full_payload
    while len(_RESULT_CACHE) > _CACHE_MAX:
        _RESULT_CACHE.popitem(last=False)

    if include_all_trades:
        return full_payload
    return {k: v for k, v in full_payload.items() if k != "allTrades"}


def export_backtest_csv(
    conn: sqlite3.Connection,
    *,
    start_date: str = "",
    end_date: str = "",
    days: int = 30,
    universe: str = "all",
    mode: str = "matrix",
    tp_r: float = 2.0,
    max_hold_bars: int = 24,
    skip_btc_long: bool = True,
    extended: bool = False,
) -> tuple[str, bytes]:
    """导出完整回测明细（UTF-8 BOM CSV，macOS Excel / Numbers 直接双击打开零乱码）。"""
    res = run_backtest(
        conn,
        start_date=start_date,
        end_date=end_date,
        days=days,
        universe=universe,
        mode=mode,
        tp_r=tp_r,
        max_hold_bars=max_hold_bars,
        skip_btc_long=skip_btc_long,
        extended=extended,
        include_all_trades=True,
    )
    meta = res["meta"]
    trades = res.get("allTrades") or []
    fname = f"Backtest-{meta['mode']}-{meta['universe']}-{meta['startDate']}_to_{meta['endDate']}.csv"

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "日期",
        "入场收线(UTC+8)",
        "资产",
        "名称",
        "大类",
        "赛道",
        "方向",
        "4H共振",
        "4H形态",
        "15M分类",
        "15M形态",
        "Entry入场价",
        "SL止损价",
        "止损风险%",
        f"TP目标({meta['tpR']}R)",
        "Exit出场价",
        "出场时间(UTC+8)",
        "结果",
        "P&L (R)",
        "P&L (%)",
    ])
    out_map = {"win": "止盈", "loss": "止损", "flat": "超时平仓"}
    for r in trades:
        w.writerow([
            r["trade_date"],
            r["close_time_cn"],
            r["symbol"],
            r["name"],
            r["group_label"],
            r["sector_label"],
            "做空" if r["direction"] == "short" else "做多",
            "是" if r["aligned_4h"] else "否",
            r["pattern_4h"],
            r["signal_cat"],
            r["pattern_15m"],
            r["entry_price"],
            r["sl_price"],
            r["risk_pct"],
            r["tp_price"],
            r["exit_price"],
            r["exit_time_cn"],
            out_map.get(r["outcome"], r["outcome"]),
            r["pnl_r"],
            r["pnl_pct"],
        ])
    return fname, ("\ufeff" + buf.getvalue()).encode("utf-8")
