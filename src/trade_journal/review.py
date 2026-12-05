"""每日系统复盘与周度迭代引擎（24h 零前视信号评估 + Hypothetical P&L 台账 + Asset-by-Asset 4H/15M 标注复盘 + Excel CSV 导出）。

核心原则：
1. 聚焦整套系统全天候（24h）客观有效性（不按人工醒着时段截断），逐根 15M 收盘零前视模拟。
2. 每日产出三层闭环：
   - 叙事与走势复盘（文字 + 每日候选反思池）
   - Asset-by-Asset 4H 定调 + 15M 实战标注双列图（图上直接标出 Entry / SL / TP / Exit）
   - 完整 Hypothetical P&L 台账（可交互标记「会进 / 跳过」+ 一键导出 Excel UTF-8 BOM CSV）
3. 日记录、周迭代：每日反思先存入候选池，每周拉通汇总验证后再决定是否升级系统规则或 Playbook。
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from . import db, market, signals

REVIEW_ASSET_ORDER = ("GOLD", "SPX", "NDX", "DJI", "SILVER", "WTI", "BTC", "ETH")


def _fmt_px(v: float | None) -> str:
    if v is None:
        return "--"
    av = abs(float(v))
    if av >= 10000:
        return f"{v:,.1f}"
    if av >= 100:
        return f"{v:,.2f}"
    return f"{v:.3f}"


def _day_bounds(review_date: str) -> tuple[int, int]:
    """返回 review_date 当日 00:00 到次日 00:00 (UTC+8) 的时间戳区间。"""
    y, m, d = [int(x) for x in review_date.split("-")]
    start_dt = datetime(y, m, d, 0, 0, tzinfo=db.CN)
    end_dt = start_dt + timedelta(days=1)
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def _load_bars(conn: sqlite3.Connection, symbol: str, interval: str) -> list[dict[str, Any]]:
    sym, _, _ = market.normalize_symbol(symbol)
    rows = conn.execute(
        "SELECT ts AS time, open, high, low, close, volume FROM candles WHERE symbol=? AND interval=? ORDER BY ts ASC",
        (sym, interval),
    ).fetchall()
    return [dict(r) for r in rows]


def _summarize_4h_state(b4_upto: list[dict[str, Any]], now_ts: int) -> tuple[str | None, str]:
    """返回截至 now_ts 已收盘 4H K 线的定调方向与简洁形态描述。"""
    w4 = signals.detect_wick_rejections(
        b4_upto, window_bars=signals.VISIBLE_RANGE_BARS, recent_scan=12, bar_seconds=14400, now_ts=now_ts
    )
    e4 = signals.detect_engulfing_reversals(
        b4_upto, window_bars=signals.VISIBLE_RANGE_BARS, recent_scan=12, bar_seconds=14400, now_ts=now_ts
    )
    f4 = signals.detect_momentum_fade(
        b4_upto, window_bars=signals.VISIBLE_RANGE_BARS, min_slope_1=0.10, bar_seconds=14400, now_ts=now_ts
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


def scan_day_hypothetical_signals(
    conn: sqlite3.Connection,
    review_date: str,
    *,
    symbols: tuple[str, ...] = REVIEW_ASSET_ORDER,
    max_hold_bars: int = 24,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """对 review_date（UTC+8 全天 24h）做零前视 15M 信号逐根回放并计算 Hypothetical P&L。

    返回 (signals_list, asset_summaries)。
    """
    day_start, day_end = _day_bounds(review_date)
    all_rows: list[dict[str, Any]] = []
    asset_summaries: dict[str, dict[str, Any]] = {}

    for sym in symbols:
        b4 = _load_bars(conn, sym, "4h")
        b15 = _load_bars(conn, sym, "15m")
        day_b15 = [b for b in b15 if day_start <= int(b["time"]) < day_end]
        if day_b15:
            o_px = float(day_b15[0]["open"])
            c_px = float(day_b15[-1]["close"])
            hi_b = max(day_b15, key=lambda x: float(x["high"]))
            lo_b = min(day_b15, key=lambda x: float(x["low"]))
            asset_summaries[sym] = {
                "symbol": sym,
                "open": round(o_px, 4),
                "close": round(c_px, 4),
                "dayPct": round((c_px - o_px) / o_px * 100.0, 2) if o_px > 0 else 0.0,
                "high": round(float(hi_b["high"]), 4),
                "highTime": datetime.fromtimestamp(int(hi_b["time"]), tz=db.CN).strftime("%H:%M"),
                "low": round(float(lo_b["low"]), 4),
                "lowTime": datetime.fromtimestamp(int(lo_b["time"]), tz=db.CN).strftime("%H:%M"),
                "barCount": len(day_b15),
            }
        else:
            asset_summaries[sym] = {"symbol": sym, "barCount": 0}

        if len(b15) < 40:
            continue

        seen_keys: set[tuple[str, int]] = set()
        sym_rows: list[dict[str, Any]] = []
        for i in range(40, len(b15)):
            bar = b15[i]
            bar_ts = int(bar["time"])
            if bar_ts < day_start or bar_ts >= day_end:
                continue
            close_ts = bar_ts + 900
            b4_upto = [x for x in b4 if int(x["time"]) < close_ts]
            bias4, pat4 = _summarize_4h_state(b4_upto, close_ts)

            sub15 = b15[: i + 1]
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

            # 同一点（同一根 15M 收盘 + 同方向）多信号自动合并为 1 笔共振仓位，绝不重复开 2 仓
            by_dir: dict[str, list[tuple[str, int, str, float, float]]] = {}
            for w in w15:
                by_dir.setdefault(w["bias"], []).append(("15M长影线", int(w["time"]), w["label"], float(w["high"]), float(w["low"])))
            for e in e15:
                by_dir.setdefault(e["bias"], []).append(("15M吞没", int(e["time"]), e["label"], float(e["high"]), float(e["low"])))
            if f15 and (bias4 is None or f15["bias"] == bias4):
                # 仅当该背离点是首次被确认（未在更早 K 线记录过同向该背离）时并入当前柱
                fade_key = (f"fade:{f15['bias']}", int(f15["time"]))
                if fade_key not in seen_keys:
                    seen_keys.add(fade_key)
                    by_dir.setdefault(f15["bias"], []).append(("15M背离", bar_ts, f15["label"], float(bar["high"]), float(bar["low"])))

            for direction, items in by_dir.items():
                bar_key = (direction, bar_ts)
                if bar_key in seen_keys:
                    continue
                seen_keys.add(bar_key)

                cats = []
                lbls = []
                for c_name, _, c_lbl, _, _ in items:
                    if c_name not in cats:
                        cats.append(c_name)
                    if c_lbl not in lbls:
                        lbls.append(c_lbl)
                sig_cat = "双信号共振" if len(cats) >= 2 else cats[0]
                lbl = " + ".join(lbls)
                # 极值优先取长影线/吞没对应的结构针尖（若多信号重合则取最外侧极值以防止损过窄）
                sh = max(it[3] for it in items)
                sl_px = min(it[4] for it in items)
                entry = float(bar["close"])
                sig_ts = bar_ts

                fut = b15[i + 1 : i + 1 + max_hold_bars]
                if not fut:
                    continue

                if direction == "short":
                    raw_sl = sh * 1.0008
                    risk = max(raw_sl - entry, entry * 0.0025)
                    if risk > entry * 0.02:
                        risk = entry * 0.015
                    sl_val = entry + risk
                    tp1 = entry - risk * 1.5
                    tp2 = entry - risk * 2.0
                    mfe_pct = max((entry - float(x["low"])) / entry * 100.0 for x in fut)
                    mae_pct = max((float(x["high"]) - entry) / entry * 100.0 for x in fut)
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
                        if float(x["low"]) <= tp2:
                            outcome = "win"
                            pnl_r = 2.0
                            exit_px = tp2
                            exit_ts = int(x["time"]) + 900
                            break
                        if float(x["low"]) <= tp1 and outcome == "flat":
                            outcome = "win"
                            pnl_r = 1.5
                            exit_px = tp1
                            exit_ts = int(x["time"]) + 900
                    pnl_pct = (entry - exit_px) / entry * 100.0
                else:
                    raw_sl = sl_px * 0.9992
                    risk = max(entry - raw_sl, entry * 0.0025)
                    if risk > entry * 0.02:
                        risk = entry * 0.015
                    sl_val = entry - risk
                    tp1 = entry + risk * 1.5
                    tp2 = entry + risk * 2.0
                    mfe_pct = max((float(x["high"]) - entry) / entry * 100.0 for x in fut)
                    mae_pct = max((entry - float(x["low"])) / entry * 100.0 for x in fut)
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
                        if float(x["high"]) >= tp2:
                            outcome = "win"
                            pnl_r = 2.0
                            exit_px = tp2
                            exit_ts = int(x["time"]) + 900
                            break
                        if float(x["high"]) >= tp1 and outcome == "flat":
                            outcome = "win"
                            pnl_r = 1.5
                            exit_px = tp1
                            exit_ts = int(x["time"]) + 900
                    pnl_pct = (exit_px - entry) / entry * 100.0

                risk_pct = risk / entry * 100.0
                sym_rows.append({
                    "review_date": review_date,
                    "symbol": sym,
                    "signal_ts": sig_ts,
                    "close_ts": close_ts,
                    "close_time_cn": datetime.fromtimestamp(close_ts, tz=db.CN).strftime("%m-%d %H:%M"),
                    "direction": direction,
                    "pattern_4h": pat4,
                    "bias_4h": bias4 or "",
                    "aligned_4h": 1 if (bias4 == direction) else 0,
                    "signal_cat": sig_cat,
                    "pattern_15m": lbl,
                    "entry_price": round(entry, 4),
                    "sl_price": round(sl_val, 4),
                    "tp_price": round(tp2, 4),
                    "risk_pct": round(risk_pct, 2),
                    "exit_price": round(exit_px, 4),
                    "exit_ts": exit_ts,
                    "exit_time_cn": datetime.fromtimestamp(exit_ts, tz=db.CN).strftime("%m-%d %H:%M"),
                    "outcome": outcome,
                    "pnl_r": round(pnl_r, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "mfe_pct": round(mfe_pct, 2),
                    "mae_pct": round(mae_pct, 2),
                    "exec_status": "executed",
                })

        # 单标的持仓互斥：同一时间最多持有 1 笔在途仓位；第 1 笔未出场前的新信号标记为持仓中忽略（不重复开仓/不计入 P&L）
        sym_rows.sort(key=lambda r: r["close_ts"])
        open_until = 0
        open_dir = ""
        for r in sym_rows:
            if r["close_ts"] < open_until:
                r["exec_status"] = "ignored_same" if r["direction"] == open_dir else "ignored_opp"
            else:
                r["exec_status"] = "executed"
                open_until = int(r["exit_ts"])
                open_dir = r["direction"]
        all_rows.extend(sym_rows)

    all_rows.sort(key=lambda r: (REVIEW_ASSET_ORDER.index(r["symbol"]) if r["symbol"] in REVIEW_ASSET_ORDER else 99, r["close_ts"]))
    return all_rows, asset_summaries


def compute_ledger_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """默认严格按「真实单仓口径（exec_status == 'executed'）」计算 Hypothetical P&L，避免重叠信号虚增。"""
    def _agg(sub: list[dict[str, Any]]) -> dict[str, Any]:
        w = sum(1 for x in sub if x["outcome"] == "win")
        l = sum(1 for x in sub if x["outcome"] == "loss")
        f = len(sub) - w - l
        decided = w + l
        return {
            "total": len(sub),
            "win": w,
            "loss": l,
            "flat": f,
            "winRate": round(w / decided * 100.0, 1) if decided else 0.0,
            "netR": round(sum(float(x.get("pnl_r") or 0) for x in sub), 2),
            "netPct": round(sum(float(x.get("pnl_pct") or 0) for x in sub), 2),
        }

    exec_rows = [r for r in rows if (r.get("exec_status") or "executed") == "executed"]
    ignored_rows = [r for r in rows if (r.get("exec_status") or "executed") != "executed"]

    by_asset = {
        sym: _agg([r for r in exec_rows if r["symbol"] == sym])
        for sym in REVIEW_ASSET_ORDER
        if any(r["symbol"] == sym for r in exec_rows)
    }
    by_cat = {
        cat: _agg([r for r in exec_rows if r["signal_cat"] == cat])
        for cat in ("双信号共振", "15M长影线", "15M吞没", "15M背离")
        if any(r["signal_cat"] == cat for r in exec_rows) or cat != "双信号共振"
    }
    human_take = [r for r in exec_rows if r.get("user_verdict") == "take"]
    human_skip = [r for r in exec_rows if r.get("user_verdict") == "skip"]
    return {
        "overall": _agg(exec_rows),
        "rawOverall": _agg(rows),
        "ignoredCount": len(ignored_rows),
        "aligned4h": _agg([r for r in exec_rows if int(r.get("aligned_4h") or 0) == 1]),
        "unaligned": _agg([r for r in exec_rows if int(r.get("aligned_4h") or 0) == 0]),
        "byAsset": by_asset,
        "byCategory": by_cat,
        "humanTake": _agg(human_take),
        "humanSkip": _agg(human_skip),
    }


def _sync_review_signals(conn: sqlite3.Connection, review_date: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """写入/刷新当日 Hypothetical P&L 台账，同时保留用户已标注的 user_verdict 与 user_note。"""
    existing = {
        (r["symbol"], r["direction"], int(r["signal_ts"])): (r["user_verdict"], r["user_note"])
        for r in conn.execute(
            "SELECT symbol, direction, signal_ts, user_verdict, user_note FROM review_signals WHERE review_date=?",
            (review_date,),
        ).fetchall()
    }
    conn.execute("DELETE FROM review_signals WHERE review_date=?", (review_date,))
    for r in rows:
        uv, un = existing.get((r["symbol"], r["direction"], int(r["signal_ts"])), ("", ""))
        conn.execute(
            """
            INSERT INTO review_signals (
                review_date, symbol, signal_ts, close_ts, close_time_cn, direction,
                pattern_4h, bias_4h, aligned_4h, signal_cat, pattern_15m,
                entry_price, sl_price, tp_price, risk_pct,
                exit_price, exit_ts, exit_time_cn, outcome,
                pnl_r, pnl_pct, mfe_pct, mae_pct, exec_status, user_verdict, user_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_date, r["symbol"], r["signal_ts"], r["close_ts"], r["close_time_cn"], r["direction"],
                r["pattern_4h"], r["bias_4h"], r["aligned_4h"], r["signal_cat"], r["pattern_15m"],
                r["entry_price"], r["sl_price"], r["tp_price"], r["risk_pct"],
                r["exit_price"], r["exit_ts"], r["exit_time_cn"], r["outcome"],
                r["pnl_r"], r["pnl_pct"], r["mfe_pct"], r["mae_pct"], r.get("exec_status", "executed"), uv, un,
            ),
        )
    conn.commit()
    return list_review_signals(conn, review_date)


def list_review_signals(conn: sqlite3.Connection, review_date: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM review_signals WHERE review_date=? ORDER BY id ASC",
        (review_date,),
    ).fetchall()
    return [dict(r) for r in rows]


def build_default_review_markdown(
    review_date: str,
    signals_rows: list[dict[str, Any]],
    asset_summaries: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    *,
    narrative_md: str = "",
    reflections: list[str] | None = None,
) -> tuple[str, str, str]:
    """构造 Asset-by-Asset 复盘 Markdown（每个资产配 4H 定调 + 15M 当日标注双列图）。"""
    ov = stats["overall"]
    al = stats["aligned4h"]
    ign = int(stats.get("ignoredCount") or 0)
    title = f"Daily Review · {review_date}｜系统真实单仓评估（{ov['total']} 笔 · 胜率 {ov['winRate']}% · 净 {ov['netR']:+.1f}R）"
    summary = f"全天候 24h 真实单仓口径共执行 {ov['total']} 笔交易（同点合并 + 单标的互斥，已滤除 {ign} 条持仓中重叠信号），{ov['win']}赢/{ov['loss']}亏/{ov['flat']}平，净 {ov['netR']:+.1f}R。"

    lines: list[str] = [
        f"# {title}",
        "",
        f"> **复盘日期（UTC+8）**：`{review_date}` ｜ **仓位口径**：同点多信号合并为 1 仓 + 单标的同一时间最多 1 笔在途仓位（已滤除 `{ign}` 条持仓中重叠信号） ｜ **迭代纪律**：日记录、周迭代",
        "",
    ]
    if narrative_md.strip():
        lines.extend([narrative_md.strip(), "", "---", ""])
    else:
        lines.extend([
            "## 一、当日系统 Hypothetical P&L 总览（真实单仓口径）",
            "",
            f"- **大方向结论**：全天 8 大宏观资产按「同点合并 + 单标的互斥 1 仓」共执行 `{ov['total']}` 笔 15M 交易（另滤除 `{ign}` 条持仓中重叠信号），模拟结果 **{ov['win']} 赢 / {ov['loss']} 亏 / {ov['flat']} 平**（胜率 **`{ov['winRate']}%`**，净 Hypothetical P&L **`{ov['netR']:+.1f}R`** / `{ov['netPct']:+.2f}%`）。",
            f"- **4H 共振 vs 仅 15M**：4H 同向共振 `{al['total']}` 笔（胜率 `{al['winRate']}%`，净 `{al['netR']:+.1f}R`）；无 4H 单独 15M `{stats['unaligned']['total']}` 笔（胜率 `{stats['unaligned']['winRate']}%`，净 `{stats['unaligned']['netR']:+.1f}R`）。",
            "",
            "---",
            "",
        ])

    lines.extend([
        "## 二、按资产逐个带图复盘（Asset-by-Asset · 4H 定调 + 15M 标注）",
        "",
        "> 每组左侧为 **4H 定调图**，右侧为 **15M 当日实战回放图**（图上只标出真实单仓执行的每一笔 `Entry / SL / TP` 与盈亏结果；点击上方台账任意行可聚焦该笔的精确参考线，点图表标题可弹完整四联图）。",
        "",
    ])

    for sym in REVIEW_ASSET_ORDER:
        sub = [r for r in signals_rows if r["symbol"] == sym and (r.get("exec_status") or "executed") == "executed"]
        sub_ign = sum(1 for r in signals_rows if r["symbol"] == sym and (r.get("exec_status") or "executed") != "executed")
        asum = asset_summaries.get(sym) or {}
        ast = stats["byAsset"].get(sym) or {"total": 0, "win": 0, "loss": 0, "flat": 0, "winRate": 0.0, "netR": 0.0}
        if asum.get("barCount"):
            move_txt = f"全天开 `{_fmt_px(asum['open'])}` → 收 `{_fmt_px(asum['close'])}`（`{asum['dayPct']:+.2f}%`），振幅 `{_fmt_px(asum['low'])}`（{asum['lowTime']}）– `{_fmt_px(asum['high'])}`（{asum['highTime']}）"
        else:
            move_txt = "当日暂无 15M 缓存"
        ign_note = f" · 滤除 {sub_ign} 条持仓重叠" if sub_ign else ""
        lines.append(f"### {sym} — 真实单仓 {ast['total']} 笔（{ast['win']}赢 / {ast['loss']}亏 / {ast['flat']}平 · 净 `{ast['netR']:+.1f}R`{ign_note}）")
        lines.append(f"- **当日走势**：{move_txt}。")
        if sub:
            for r in sub[:8]:
                dir_cn = "空" if r["direction"] == "short" else "多"
                al_cn = "4H共振" if r["aligned_4h"] else "仅15M"
                out_cn = f"✅ +{r['pnl_r']:.1f}R" if r["outcome"] == "win" else (f"❌ -1.0R" if r["outcome"] == "loss" else f"➖ 平({r['pnl_pct']:+.2f}%)")
                lines.append(
                    f"- `{r['close_time_cn'][6:]}` **{dir_cn} · {r['signal_cat']}（{r['pattern_15m']}）** [{al_cn} · 4H:`{r['pattern_4h']}`]："
                    f"Entry `{_fmt_px(r['entry_price'])}` · SL `{_fmt_px(r['sl_price'])}` (`{r['risk_pct']:.2f}%`) · Exit `{_fmt_px(r['exit_price'])}` → **{out_cn}**（MFE `+{r['mfe_pct']:.2f}%` / MAE `-{r['mae_pct']:.2f}%`）"
                )
            if len(sub) > 8:
                lines.append(f"- *（另有 {len(sub) - 8} 笔完整记录见上方交互台账与 Excel 导出）*")
        else:
            lines.append("- 今日 24h 未触发符合门槛的 15M 信号。")
        lines.append("")
        lines.append(f"[[REVIEW_CHARTS:{sym}:4h,{sym}:15m@{review_date}]]")
        lines.append("")

    refl_list = reflections if reflections is not None else [
        "【待验证观察】记录今天哪类信号一眼看过去「肉眼愿意进」，哪类属于噪音或逆宏观叙事的陷阱——攒够一周再统一决定是否迭代规则。",
    ]
    lines.extend([
        "---",
        "",
        "## 三、当日候选反思（先入观察池，每周汇总验证后再迭代）",
        "",
    ])
    for idx, rf in enumerate(refl_list, 1):
        lines.append(f"{idx}. {rf}")

    return title, summary, "\n".join(lines).strip()


def _normalize_review_row(conn: sqlite3.Connection, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    target = str(item.get("review_date") or "")
    sigs = list_review_signals(conn, target)
    try:
        item["reflections"] = json.loads(item.get("reflections_json") or "[]")
    except Exception:
        item["reflections"] = []
    item["stats"] = compute_ledger_stats(sigs)
    item["signals"] = sigs
    item["manual_review"] = (item.get("manual_review") or "").strip()
    item["actual_pnl"] = (item.get("actual_pnl") or "").strip()
    item["actual_trades"] = item.get("actual_trades")
    item["manual_updated_at"] = item.get("manual_updated_at") or ""
    item["has_manual_review"] = bool(item["manual_review"] or item["actual_pnl"] or item["actual_trades"] is not None)
    item["is_weekend"] = db.is_weekend_date(target)
    return item


def get_or_create_review(
    conn: sqlite3.Connection,
    review_date: str | None = None,
    *,
    regenerate: bool = False,
) -> dict[str, Any]:
    target = (review_date or "").strip() or db.latest_trading_date_str()
    row = conn.execute("SELECT * FROM daily_reviews WHERE review_date=?", (target,)).fetchone()
    if row and not regenerate:
        return _normalize_review_row(conn, row)

    # 周六/周日休市不自动落库生成复盘，避免污染周度/日历档案
    if not row and db.is_weekend_date(target) and not regenerate:
        latest_td = db.latest_trading_date_str()
        empty_stats = compute_ledger_stats([])
        return {
            "review_date": target,
            "title": f"周末休市 · {target}",
            "summary": "周六/周日美股休市，系统不自动生成日终复盘；请在「📊 每周迭代汇总」进行周复盘。",
            "markdown": (
                f"# 周末休市 · {target}\n\n"
                f"> 周六/周日美股休市，系统仅在 **周一至周五** 自动生成 24h 系统复盘与 Hypothetical P&L 台账。请查看最近交易日（`{latest_td}`）或切换至 **「📊 每周迭代汇总」**。\n"
            ),
            "reflections": [],
            "stats": empty_stats,
            "signals": [],
            "manual_review": "",
            "actual_pnl": "",
            "actual_trades": None,
            "manual_updated_at": "",
            "has_manual_review": False,
            "edited_by_user": 0,
            "updated_at": db.now_iso(),
            "is_weekend": True,
        }

    raw_rows, asset_summaries = scan_day_hypothetical_signals(conn, target)
    saved_sigs = _sync_review_signals(conn, target, raw_rows)
    stats = compute_ledger_stats(saved_sigs)
    prev_refl = json.loads(row["reflections_json"] or "[]") if row else None
    title, summary, md = build_default_review_markdown(
        target, saved_sigs, asset_summaries, stats, reflections=prev_refl
    )
    now = db.now_iso()
    refl_json = json.dumps(prev_refl if prev_refl is not None else [], ensure_ascii=False)
    stats_json = json.dumps(stats, ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO daily_reviews (review_date, title, summary, markdown, reflections_json, stats_json, edited_by_user, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
        ON CONFLICT(review_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            stats_json=excluded.stats_json,
            edited_by_user=0,
            updated_at=excluded.updated_at
        """,
        (target, title, summary, md, refl_json, stats_json, now),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_reviews WHERE review_date=?", (target,)).fetchone()
    return _normalize_review_row(conn, fresh)


def save_review(
    conn: sqlite3.Connection,
    review_date: str,
    title: str,
    markdown: str,
    reflections: list[str] | None = None,
) -> dict[str, Any]:
    now = db.now_iso()
    sigs = list_review_signals(conn, review_date)
    if not sigs:
        raw_rows, _ = scan_day_hypothetical_signals(conn, review_date)
        sigs = _sync_review_signals(conn, review_date, raw_rows)
    stats = compute_ledger_stats(sigs)
    clean_title = (title or f"Daily Review · {review_date}").strip()
    clean_md = (markdown or "").strip()
    summary = ""
    for ln in clean_md.splitlines():
        s = ln.strip().lstrip(">").strip()
        if s and not s.startswith("#") and not s.startswith("|") and not s.startswith("---") and not s.startswith("[["):
            summary = s[:180]
            break
    prev = conn.execute("SELECT reflections_json FROM daily_reviews WHERE review_date=?", (review_date,)).fetchone()
    refl_list = reflections if reflections is not None else (json.loads(prev["reflections_json"] or "[]") if prev else [])
    conn.execute(
        """
        INSERT INTO daily_reviews (review_date, title, summary, markdown, reflections_json, stats_json, edited_by_user, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(review_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            reflections_json=excluded.reflections_json,
            stats_json=excluded.stats_json,
            edited_by_user=1,
            updated_at=excluded.updated_at
        """,
        (
            review_date,
            clean_title,
            summary,
            clean_md,
            json.dumps(refl_list, ensure_ascii=False),
            json.dumps(stats, ensure_ascii=False),
            now,
        ),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_reviews WHERE review_date=?", (review_date,)).fetchone()
    return _normalize_review_row(conn, fresh)


def save_manual_review(
    conn: sqlite3.Connection,
    review_date: str,
    manual_review: str = "",
    actual_pnl: str = "",
    actual_trades: int | None = None,
) -> dict[str, Any]:
    """保存交易员手动复盘笔记与当日实盘笔数/盈亏（不影响机器自动复盘与信号台账）。"""
    target = (review_date or "").strip() or db.latest_trading_date_str()
    row = conn.execute("SELECT * FROM daily_reviews WHERE review_date=?", (target,)).fetchone()
    if not row:
        if db.is_weekend_date(target):
            now0 = db.now_iso()
            conn.execute(
                """
                INSERT INTO daily_reviews (review_date, title, summary, markdown, reflections_json, stats_json, edited_by_user, updated_at)
                VALUES (?, ?, ?, ?, '[]', '{}', 0, ?)
                """,
                (target, f"周末复盘备注 · {target}", "手动复盘记录", f"# 周末复盘备注 · {target}\n", now0),
            )
            conn.commit()
        else:
            get_or_create_review(conn, target, regenerate=False)

    clean_manual = (manual_review or "").strip()
    clean_pnl = (actual_pnl or "").strip()[:60]
    clean_trades = int(actual_trades) if actual_trades is not None else None
    now = db.now_iso()
    conn.execute(
        """
        UPDATE daily_reviews
        SET manual_review=?,
            actual_pnl=?,
            actual_trades=?,
            manual_updated_at=?
        WHERE review_date=?
        """,
        (clean_manual, clean_pnl, clean_trades, now, target),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_reviews WHERE review_date=?", (target,)).fetchone()
    return _normalize_review_row(conn, fresh)


def update_signal_verdict(
    conn: sqlite3.Connection,
    signal_id: int,
    *,
    user_verdict: str | None = None,
    user_note: str | None = None,
) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM review_signals WHERE id=?", (signal_id,)).fetchone()
    if not row:
        return None
    v = row["user_verdict"] if user_verdict is None else (user_verdict if user_verdict in ("take", "skip", "") else "")
    n = row["user_note"] if user_note is None else str(user_note).strip()[:240]
    conn.execute("UPDATE review_signals SET user_verdict=?, user_note=? WHERE id=?", (v, n, signal_id))
    conn.commit()
    updated = dict(conn.execute("SELECT * FROM review_signals WHERE id=?", (signal_id,)).fetchone())
    return updated


def list_reviews(conn: sqlite3.Connection, limit: int = 45) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT review_date, title, summary, stats_json, actual_pnl, actual_trades,
               CASE WHEN TRIM(manual_review) != '' OR TRIM(actual_pnl) != '' OR actual_trades IS NOT NULL THEN 1 ELSE 0 END AS has_manual_review,
               edited_by_user, updated_at, manual_updated_at
        FROM daily_reviews
        ORDER BY review_date DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["has_manual_review"] = bool(d.get("has_manual_review"))
        try:
            d["overall"] = (json.loads(d.get("stats_json") or "{}")).get("overall") or {}
        except Exception:
            d["overall"] = {}
        out.append(d)
    return out


def export_signals_csv(
    conn: sqlite3.Connection,
    review_date: str | None = None,
    week_key: str | None = None,
    *,
    include_ignored: bool = False,
) -> tuple[str, bytes]:
    """导出 Excel 兼容的 UTF-8 BOM CSV 台账（默认导出真实单仓不重叠记录，便于 Excel 直接求和）。"""
    if week_key:
        all_rows = [dict(r) for r in conn.execute("SELECT * FROM review_signals ORDER BY review_date ASC, id ASC").fetchall()]
        rows = []
        for r in all_rows:
            try:
                y, m, d = [int(x) for x in r["review_date"].split("-")]
                iso = date(y, m, d).isocalendar()
                if f"{iso.year}-W{iso.week:02d}" == week_key:
                    rows.append(r)
            except Exception:
                pass
        fname = f"Hypothetical-PnL-{week_key}.csv"
    else:
        target = review_date or db.today_str()
        rows = list_review_signals(conn, target)
        fname = f"Hypothetical-PnL-{target}.csv"

    if not include_ignored:
        rows = [r for r in rows if (r.get("exec_status") or "executed") == "executed"]

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "日期",
        "收线时间(UTC+8)",
        "资产",
        "仓位状态",
        "方向",
        "4H形态",
        "4H共振",
        "15M分类",
        "15M形态",
        "Entry入场价",
        "SL止损价",
        "止损风险%",
        "TP目标价(2R)",
        "Exit出场价",
        "出场时间(UTC+8)",
        "结果",
        "Hypothetical P&L (R)",
        "Hypothetical P&L (%)",
        "最大浮盈MFE%",
        "最大浮亏MAE%",
        "人工判断(你会进吗)",
        "人工备注",
    ])
    verdict_map = {"take": "会进", "skip": "跳过", "": "待复核"}
    outcome_map = {"win": "止盈", "loss": "止损", "flat": "持平/未触及"}
    status_map = {"executed": "真实单仓", "ignored_same": "持仓中(同向忽略)", "ignored_opp": "持仓中(反向忽略)"}
    for r in rows:
        st_key = r.get("exec_status") or "executed"
        w.writerow([
            r["review_date"],
            r["close_time_cn"],
            r["symbol"],
            status_map.get(st_key, st_key),
            "做空" if r["direction"] == "short" else "做多",
            r["pattern_4h"],
            "是" if r["aligned_4h"] else "否",
            r["signal_cat"],
            r["pattern_15m"],
            r["entry_price"],
            r["sl_price"],
            r["risk_pct"],
            r["tp_price"],
            r["exit_price"],
            r["exit_time_cn"],
            outcome_map.get(r["outcome"], r["outcome"]),
            r["pnl_r"] if st_key == "executed" else "",
            r["pnl_pct"] if st_key == "executed" else "",
            r["mfe_pct"],
            r["mae_pct"],
            verdict_map.get(r["user_verdict"], "待复核"),
            r["user_note"],
        ])
    # UTF-8 BOM 确保 macOS Excel / Numbers 直接双击打开中文零乱码
    return fname, ("\ufeff" + buf.getvalue()).encode("utf-8")


def build_weekly_iteration_summary(conn: sqlite3.Connection, week_key: str = "") -> dict[str, Any]:
    """按 ISO 周汇总所有每日复盘信号台账 + 候选反思池，用于每周迭代决策。"""
    rev_rows = conn.execute("SELECT * FROM daily_reviews ORDER BY review_date DESC").fetchall()
    weeks_map: dict[str, list[dict[str, Any]]] = {}
    for r in rev_rows:
        try:
            y, m, d = [int(x) for x in r["review_date"].split("-")]
            iso = date(y, m, d).isocalendar()
            wk = f"{iso.year}-W{iso.week:02d}"
        except Exception:
            continue
        weeks_map.setdefault(wk, []).append(dict(r))

    available_weeks = sorted(weeks_map.keys(), reverse=True)
    if not available_weeks:
        today_iso = datetime.now(db.CN).date().isocalendar()
        cur_wk = f"{today_iso.year}-W{today_iso.week:02d}"
        return {
            "ok": True,
            "week": cur_wk,
            "availableWeeks": [cur_wk],
            "days": [],
            "stats": compute_ledger_stats([]),
            "reflections": [],
            "signals": [],
        }

    sel_wk = week_key if week_key in weeks_map else available_weeks[0]
    wk_days = sorted(weeks_map[sel_wk], key=lambda x: x["review_date"])
    day_dates = [d["review_date"] for d in wk_days]
    ph = ",".join("?" for _ in day_dates)
    wk_sigs = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM review_signals WHERE review_date IN ({ph}) ORDER BY review_date ASC, id ASC",
            tuple(day_dates),
        ).fetchall()
    ]
    reflections_by_day = []
    for d in wk_days:
        rlist = json.loads(d.get("reflections_json") or "[]")
        if rlist:
            reflections_by_day.append({"date": d["review_date"], "items": rlist})

    return {
        "ok": True,
        "week": sel_wk,
        "availableWeeks": available_weeks,
        "days": [
            {
                "review_date": d["review_date"],
                "title": d["title"],
                "overall": (json.loads(d.get("stats_json") or "{}")).get("overall") or {},
            }
            for d in wk_days
        ],
        "stats": compute_ledger_stats(wk_sigs),
        "reflections": reflections_by_day,
        "signals": wk_sigs,
    }


def build_review_charts_bundle(
    conn: sqlite3.Connection,
    review_date: str,
    specs: list[str],
) -> dict[str, Any]:
    """返回复盘专用 4H + 15M 图表数据，其中 15M 精确带出该日全部触发信号的 Entry / SL / TP / Exit 标注。"""
    day_start, day_end = _day_bounds(review_date)
    day_sigs = list_review_signals(conn, review_date)
    sigs_by_sym: dict[str, list[dict[str, Any]]] = {}
    for s in day_sigs:
        if (s.get("exec_status") or "executed") == "executed":
            sigs_by_sym.setdefault(s["symbol"], []).append(s)

    out: dict[str, Any] = {}
    seen: set[str] = set()
    for raw in specs[:24]:
        token = raw.strip()
        if not token or ":" not in token or token in seen:
            continue
        seen.add(token)
        clean_token = token.split("@", 1)[0]
        sym_raw, iv = clean_token.split(":", 1)
        sym, _, label = market.normalize_symbol(sym_raw)
        iv = iv.strip().lower()
        bars_all = _load_bars(conn, sym, iv)
        if iv == "15m":
            # 保留当日 24h 前后充足上下文（前 24 根 + 当日全部 + 次日 16 根以看清出场走势）
            ctx_start = day_start - 24 * 900
            ctx_end = day_end + 16 * 900
            bars = [b for b in bars_all if ctx_start <= int(b["time"]) <= ctx_end]
            if not bars:
                bars = bars_all[-140:]
        else:
            # 4H 图截至次日凌晨以还原当日完整定调视角
            bars = [b for b in bars_all if int(b["time"]) <= day_end + 4 * 3600][-180:]
            if not bars:
                bars = bars_all[-180:]

        rng = signals.compute_visible_range(bars, window_bars=signals.VISIBLE_RANGE_BARS) if bars else {}
        wicks = []
        fade = None
        if iv == "4h" and bars:
            end_ts = min(day_end, int(bars[-1]["time"]) + 14400)
            w_l = signals.detect_wick_rejections(bars, window_bars=signals.VISIBLE_RANGE_BARS, recent_scan=12, bar_seconds=14400, now_ts=end_ts)[-3:]
            e_l = signals.detect_engulfing_reversals(bars, window_bars=signals.VISIBLE_RANGE_BARS, recent_scan=12, bar_seconds=14400, now_ts=end_ts)[-2:]
            wicks = sorted([*w_l, *e_l], key=lambda x: int(x["time"]))[-4:]
            fade = signals.detect_momentum_fade(bars, window_bars=signals.VISIBLE_RANGE_BARS, min_slope_1=0.10, bar_seconds=14400, now_ts=end_ts)

        last_px = float(bars[-1]["close"]) if bars else None
        first_day = next((b for b in bars if int(b["time"]) >= day_start), bars[0] if bars else None)
        chg_pct = round((last_px - float(first_day["open"])) / float(first_day["open"]) * 100.0, 2) if (last_px and first_day and float(first_day["open"]) > 0) else None

        out[token] = {
            "key": token,
            "symbol": sym,
            "label": label,
            "interval": iv,
            "lastPrice": last_px,
            "changePct": chg_pct,
            "candles": bars,
            "range": rng,
            "wicks": wicks,
            "fade": fade,
            "reviewSignals": sigs_by_sym.get(sym, []) if iv == "15m" else [],
            "dayStart": day_start,
            "dayEnd": day_end,
        }
    return {"ok": True, "reviewDate": review_date, "charts": out}
