"""每日市场早报 / Newsletter 生成器（严格遵循个人四级别嵌套、事实优先原则、全球周线流动性背景与 8 资产附图拆解）。

核心原则：
1. 事实优先（Facts over loose labels）：无法严格归类时直接呈现原始数字与客观位置，不强贴主观标签。
2. 三层递进结构：
   - 一、全球流动性背景（周线级别 · 每周更新）：美债收益率、非美主权债（日/欧债 IGOV）、美元指数（附周线图）+ 全球主要股市周线位置。
   - 二、今日市场数据事实（VIX + 昨日美股 9 大赛道分化）。
   - 三、8 大宏观资产结构拆解（1W 背景 + 4H 定方向 + 15M 入场点，每只内嵌实盘标注图）。
   - 四、今日重点催化与执行底线。
"""
from __future__ import annotations

import html as html_lib
import re
import sqlite3
from datetime import datetime
from typing import Any

from . import db, market, morning, mtf, signals

WEEKLY_EQUITY_BENCHMARKS: list[tuple[str, str]] = [
    ("SPX", "美股 标普500"),
    ("NDX", "美股 纳指100"),
    ("STOXX50", "欧洲 斯托克50"),
    ("N225", "日本 日经225"),
    ("KOSPI", "韩国 KOSPI"),
    ("SSEC", "中国 上证指数"),
    ("HSI", "香港 恒生指数"),
]

PLAYBOOK_MARKDOWN = """# 个人交易系统与赛道逻辑手册（Trading Playbook）

## 一、四级别嵌套交易逻辑（1W → 4H → 15M → 5M）

1. **周线（1W）= 全球流动性 & 静态大背景（每周更新即可）**
   - 看全球流动性（统一收益率口径：向上 = 紧缩，向下 = 放松）：美债 `2Y`（利率预期）+ `10Y`（长期资金成本）、日债 `10Y`、德债 `10Y`、美元指数 `DXY`、美元/日元及全球主要股市周线位置（各国股市位于周线高位 = 增量流动性空间有限），并结合当周 FOMC / 通胀 / 地缘新闻给出明确结论（紧缩 vs 放松、Risk-On vs Risk-Off）。
   - 看个股/资产大位置：标出周线最高点与最低点，定义超大 Range；不需要每天重算，直到逼近边界或出现强势突破/跌破才改写。

2. **4 小时线（4H）= 主战场 Range + 定方向（每日更新）**
   - 以图表默认可见 K 线的高低点定义活跃 Range（所见即所算）。
   - **定方向的 3 个核心抓手**：
     - **非对称长影线回收**：区间高位/双顶留长上影线 → 偏空定调；低位/双底留长下影线 → 偏多定调。
     - **动能背离（两种）**：① **MACD 顶/底背离**；② **斜率衰减（球体运动）**——上涨第一波陡、第二波缓、第三波走平却创新高是极佳反转点；底部弧形底大概率迎来较大反弹。
     - **过滤与失效铁律**：上下对称十字星无意义；一旦后续 K 线突破旧上影线高点（或跌破旧下影线低点），旧信号**立即作废**；若 4H 走出清晰向上突破结构（如头肩底突破），即不再看空。

3. **15 分钟（15M）& 5 分钟（5M）= 看结构 + 精准入场**
   - 只看清晰经典形态：**双底/双顶、W 底/W 顶、头肩底/头肩顶、N 字形**（不管下降趋势线突破）；看不出就不强标。
   - **精准扳机**：4H 定好方向后，等 15m 再次回到关键区间并留出同向长影线作为 Entry。
   - **止盈止损节奏**：以 **1%–2%（约 2%）** 为主，不画过宽、需多日才能到达的目标。

---

## 二、表达与板块逻辑

- **事实优先**：当市场状态无法严格归类时，只陈述真实数字与可观察现象（例如 VIX 现报、60 日分位、近 5 日波动相对 60 日的变化），不做过度主观贴标签。
- **Step 1 · 8 大宏观资产**：`SPX / DJI / NDX / GOLD / SILVER / WTI / BTC / ETH`（4H × 15M 双列盯盘；**BTC 专项风控**：考虑长尾风险，不做多 BTC）。
- **Step 2 · 代表性板块 ETF**：`SMH / QQQ / BUG / IGV / XBI / XLV / UFO / URA / DRAM / EWY / SCHD`。
- **Step 3 · 9 大细分赛道（3A–3I）**：
  - **AI 利好**：算力芯片与设备（`3A`，纯大模型仅计 `Anthropic`）、存储 HBM 与光通信（`3B`）、能源/核电/液冷散热（`3C`）、**网络安全 & 边缘网络**（`3D`：`PANW / CRWD / NET / ZS`）。
  - **AI 利空对照**：传统按席位收费的 **SaaS**（`3E`：`Salesforce / Figma / Adobe / ServiceNow`，对照 AI 原生 `Palantir`）。
  - **长期前沿与防御**：商业航天（`3F`：`SpaceX / Rocket Lab / ASTS`）、AI 创新药与生命健康（`3G`：`LLY / NVO / MRNA / PFE / RXRX / TEM / SDGR / ISRG`）、科技巨头与情绪（`3H`）、红利消费防御（`3I`：`KO / PG / COST / WMT`，对照 `SCHD`）。
"""


def _fmt_pct(v: float | None) -> str:
    if v is None:
        return "--"
    return f"{v:+.2f}%"


def _fmt_px(v: float | None, unit: str = "") -> str:
    if v is None:
        return "--"
    if abs(v) >= 1000:
        return f"{v:,.1f}{unit}"
    return f"{v:.2f}{unit}"


def _weekly_context_snapshot(conn: sqlite3.Connection, symbol: str) -> dict[str, Any]:
    """读取单个标的近 78 周周线事实（现价、近 4 周涨跌、78 周区间与百分比位置）。"""
    sym, _, label = market.normalize_symbol(symbol)
    try:
        w = market.get_candles(conn, sym, "1wk", force=False, allow_network=False, extended=False)
        bars = w.get("candles") or []
    except market.MarketError:
        bars = []
    if not bars:
        return {"symbol": sym, "label": label, "available": False}
    rng = signals.compute_visible_range(bars, window_bars=78)
    last_c = float(bars[-1]["close"])
    prev_c = float(bars[-2]["close"]) if len(bars) >= 2 else last_c
    w4_c = float(bars[-5]["close"]) if len(bars) >= 5 else prev_c
    wk1_pct = round((last_c / prev_c - 1.0) * 100.0, 2) if prev_c else 0.0
    wk4_pct = round((last_c / w4_c - 1.0) * 100.0, 2) if w4_c else 0.0
    return {
        "symbol": sym,
        "label": label,
        "available": True,
        "price": round(last_c, 2),
        "wk1Pct": wk1_pct,
        "wk4Pct": wk4_pct,
        "low": rng.get("low"),
        "high": rng.get("high"),
        "posPct": rng.get("posPct"),
        "distLowPct": rng.get("distLowPct"),
        "distHighPct": rng.get("distHighPct"),
    }


def build_daily_briefing_payload(conn: sqlite3.Connection, brief_date: str | None = None) -> dict[str, Any]:
    """基于实时数据库行情生成严格「事实优先 + 周线流动性 + 8 资产附图拆解」的 Daily Market Write-up。"""
    today = brief_date or db.today_str()
    now_dt = datetime.now(db.CN)
    week_label = f"{now_dt.isocalendar().year}-W{now_dt.isocalendar().week:02d}"

    summary = morning.build_morning_summary(conn, force=False, allow_network=False)
    radar = signals.scan_core_signals(conn, extended=False)

    vix = summary.get("vix") or {}
    thermo = summary.get("thermometer") or {}
    cats = summary.get("catalysts") or {}
    matrix = radar.get("matrix") or []
    by_sym = radar.get("bySymbol") or {}

    vix_px = vix.get("price")
    vix_day = vix.get("dayPct")
    vix_wk = vix.get("weekPct")
    vix_p60 = vix.get("percentile60d")
    vix_p1y = vix.get("percentile1y")
    vix_sq = vix.get("squeezeRatio")
    med_pct = thermo.get("medianPct")
    avg_pct = thermo.get("meanPct")
    up_cnt = thermo.get("upCount", 0)
    dn_cnt = thermo.get("downCount", 0)
    tot_cnt = thermo.get("totalCount", 0)
    eq_date = thermo.get("latestDate") or today

    today_events = cats.get("todayEvents") or []
    upcoming_events = cats.get("upcomingEvents") or []

    # 读取周线全球流动性事实（统一收益率口径：美债 2Y + 10Y，不混用价格 ETF）
    us2y = _weekly_context_snapshot(conn, "US2Y")
    us10y = _weekly_context_snapshot(conn, "US10Y")
    dxy = _weekly_context_snapshot(conn, "DXY")
    usdjpy = _weekly_context_snapshot(conn, "USDJPY")

    eq_weekly = []
    for sym, cn_name in WEEKLY_EQUITY_BENCHMARKS:
        snap = _weekly_context_snapshot(conn, sym)
        snap["cnName"] = cn_name
        eq_weekly.append(snap)

    # 基于 2Y/10Y/DXY 自动给一个清晰的大方向结论
    tight_signals = sum(
        1 for x in (us2y, us10y, dxy)
        if x.get("available") and ((x.get("posPct") or 0) >= 65.0 or (x.get("wk4Pct") or 0) > 1.0)
    )
    ease_signals = sum(
        1 for x in (us2y, us10y, dxy)
        if x.get("available") and ((x.get("posPct") or 100) <= 35.0 and (x.get("wk4Pct") or 0) < -1.0)
    )
    if tight_signals >= 2:
        liq_verdict = "偏紧缩（Tightening）· 宏观环境偏防御 / 有条件 Risk-Off"
    elif ease_signals >= 2:
        liq_verdict = "偏放松（Easing）· 宏观环境偏向 Risk-On"
    else:
        liq_verdict = "中性拉锯 · 结构分化"

    if today_events:
        ev_titles = "、".join(e.get("title", "") for e in today_events[:2])
        headline_tag = f"{ev_titles}"
    else:
        headline_tag = f"流动性{liq_verdict.split('·')[0].strip()} · VIX {vix_px or '--'}"

    title = f"Daily Market Write-up · {today}｜{headline_tag}"

    sig_4h_syms = [r["symbol"] for r in matrix if r.get("col4h")]
    sig_15m_syms = [r["symbol"] for r in matrix if r.get("col15m")]
    one_liner = (
        f"全球流动性定调：{liq_verdict}（美债 2Y {us2y.get('price', '--')}% / 10Y {us10y.get('price', '--')}% / DXY {dxy.get('price', '--')}）；"
        f"VIX 报 {vix_px or '--'}（60 日 {vix_p60 or '--'}% 分位，近 5 日波动 {vix_sq or '--'}×）；"
        f"昨日美股自选池（{eq_date}，{tot_cnt} 只）{up_cnt} 涨 / {dn_cnt} 跌，中位数 {_fmt_pct(med_pct)}。"
    )

    lines: list[str] = [
        f"# {title}",
        "",
        f"> **更新时间（UTC+8）**：{db.now_iso().replace('T', ' ')[:19]} ｜ **周线背景周期**：`{week_label}`（每周更新）｜ **4H/15M 行情同步**：{radar.get('latestSyncCn', '--')}（最新 15m：{radar.get('latest15mBarCn', '--')}）",
        f"> **核心结论**：{one_liner}",
        "",
        "---",
        "",
        f"## 一、全球流动性背景（周线级别 · `{week_label}`，每周更新）",
        "",
        f"- **大方向结论**：当前全球流动性处于 **{liq_verdict}**（统一以收益率衡量：向上 = 收紧，向下 = 放松）。",
    ]

    if us2y.get("available"):
        lines.append(
            f"- **美国 2 年期国债收益率（`US2Y`，代表加息/降息预期）**：现报 **`{us2y['price']}%`**（近 1 周 `{_fmt_pct(us2y['wk1Pct'])}` · 近 4 周 `{_fmt_pct(us2y['wk4Pct'])}`），处于近 78 周区间 `{us2y['low']}%–{us2y['high']}%` 的 **`{us2y['posPct']}%`** 位置。"
        )
    if us10y.get("available"):
        spread_2_10 = round(float(us10y["price"]) - float(us2y["price"]), 2) if us2y.get("available") else None
        sp_txt = f"（10Y − 2Y 利差 `{spread_2_10:+.2f}%`）" if spread_2_10 is not None else ""
        lines.append(
            f"- **美国 10 年期国债收益率（`US10Y`，代表长期资金成本）**：现报 **`{us10y['price']}%`**（近 1 周 `{_fmt_pct(us10y['wk1Pct'])}` · 近 4 周 `{_fmt_pct(us10y['wk4Pct'])}`），处于近 78 周区间 `{us10y['low']}%–{us10y['high']}%` 的 **`{us10y['posPct']}%`** 位置{sp_txt}。"
        )
    if dxy.get("available"):
        lines.append(
            f"- **美元指数（`DXY`）**：现报 **`{dxy['price']}`**（近 1 周 `{_fmt_pct(dxy['wk1Pct'])}` · 近 4 周 `{_fmt_pct(dxy['wk4Pct'])}`），处于近 78 周区间 `{dxy['low']}–{dxy['high']}` 的 **`{dxy['posPct']}%`** 位置。"
        )
    if usdjpy.get("available"):
        lines.append(
            f"- **美元/日元（`USDJPY`）**：现报 **`{usdjpy['price']}`**（近 4 周 `{_fmt_pct(usdjpy['wk4Pct'])}`），处于近 78 周区间 `{usdjpy['low']}–{usdjpy['high']}` 的 **`{usdjpy['posPct']}%`** 位置。"
        )

    # 内嵌 3 张统一口径周线大图（美债 2Y 收益率 + 美债 10Y 收益率 + 美元指数 DXY）
    lines += [
        "",
        "[[CHARTS:US2Y:1wk,US10Y:1wk,DXY:1wk]]",
        "",
        "### 全球主要股市周线位置（近 78 周背景）",
        "",
        "| 市场 | 现价 | 近 1 周 | 近 4 周 | 近 78 周区间 | 周线位置 % |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    high_eq_count = 0
    for eq in eq_weekly:
        if not eq.get("available"):
            continue
        if (eq.get("posPct") or 0) >= 70.0:
            high_eq_count += 1
        lines.append(
            f"| **{eq['cnName']}** (`{eq['symbol']}`) | `{_fmt_px(eq['price'])}` | `{_fmt_pct(eq['wk1Pct'])}` | `{_fmt_pct(eq['wk4Pct'])}` | `{_fmt_px(eq['low'])}–{_fmt_px(eq['high'])}` | **`{eq['posPct']}%`** |"
        )

    lines.append("")
    lines.append(
        f"- **VIX 波动率事实**：现报 **`{vix_px or '--'}`**（日 `{_fmt_pct(vix_day)}` · 5 日 `{_fmt_pct(vix_wk)}`），处于 60 日区间 `{vix.get('low60d', '--')}–{vix.get('high60d', '--')}` 的 **`{vix_p60 or '--'}%`** 分位、1 年区间 `{vix.get('low1y', '--')}–{vix.get('high1y', '--')}` 的 **`{vix_p1y or '--'}%`** 分位；近 5 日波动为前 60 日均值的 **`{vix_sq or '--'}×`**。"
    )
    lines.append(
        f"- **全球流动性事实小结**：7 个全球主要股市中有 **{high_eq_count} / {sum(1 for e in eq_weekly if e.get('available'))} 个**处于近 78 周 `70%` 以上区间；"
        f"美债 2Y 位于周线 `{us2y.get('posPct', '--')}%`、美债 10Y 位于周线 `{us10y.get('posPct', '--')}%`、美元指数位于周线 `{dxy.get('posPct', '--')}%`。"
    )

    # 二、8 大宏观资产结构拆解（周线背景 + 4H 定方向 + 15M 入场点，每只附图！）
    lines += [
        "",
        "---",
        "",
        "## 二、8 大宏观资产结构拆解（每日更新 · 含 4H / 15M 实盘标注图）",
        "",
        "| 资产 | 周线背景 (78W) | 4H 位置 (68根) | 4H 定方向 | 15M 入场点 | 当前状态 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for row in matrix:
        sym = row["symbol"]
        info = by_sym.get(sym) or {}
        wk = info.get("wkBg") or {}
        wk_txt = f"{wk.get('posPct', '--')}%（距底 {wk.get('distLowPct', '--')}%）" if wk.get("posPct") is not None else "--"
        pos4 = f"{row['pos4h']}%" if row.get("pos4h") is not None else "--"
        c4 = " / ".join(x["badge"] for x in (row.get("col4h") or [])) or "—"
        c15 = " / ".join(x["badge"] for x in (row.get("col15m") or [])) or "—"
        if sym == "BTC":
            st = "按纪律不做多（规避长尾风险）"
        elif row.get("col4h") and row.get("col15m"):
            st = "4H+15M 同向信号已出现"
        elif row.get("col4h") and not row.get("col15m"):
            st = row.get("waitHint") or "等待 15m 同向信号"
        elif not row.get("col4h") and row.get("col15m"):
            st = "仅 15m 信号（无 4H 定调）"
        else:
            st = "暂无信号，等待中"
        lines.append(f"| **{sym}** | {wk_txt} | {pos4} | {c4} | {c15} | {st} |")

    lines.append("")
    # 按 4 组双列并排展示 8 大宏观资产 4H 标注图（视觉比例舒服、不拉成长条；若某资产触发 15m 同向信号则单独附上 15m 图）
    chart_groups = [
        ("美股核心指数（SPX & NDX）", ["SPX", "NDX"]),
        ("贵金属（GOLD & SILVER）", ["GOLD", "SILVER"]),
        ("道指 & 原油（DJI & WTI）", ["DJI", "WTI"]),
        ("加密资产（BTC & ETH）", ["BTC", "ETH"]),
    ]
    row_by_sym = {r["symbol"]: r for r in matrix}
    for grp_title, grp_syms in chart_groups:
        lines.append(f"### {grp_title}")
        specs_4h = []
        specs_15m = []
        for sym in grp_syms:
            row = row_by_sym.get(sym)
            if not row:
                continue
            info = by_sym.get(sym) or {}
            wk = info.get("wkBg") or {}
            r4 = info.get("range4h") or {}
            col4 = row.get("col4h") or []
            col15 = row.get("col15m") or []
            dir_tag = "暂无 4H 信号"
            if col4:
                dir_word = "偏空定调" if row.get("bias4h") == "short" else "偏多定调"
                dir_tag = f"4H {dir_word}（{' + '.join(x['badge'] for x in col4)}）"
            entry_tag = "等待 15M 信号" if col4 and not col15 else ("暂无 15M 信号" if not col15 else f"15M 已出：{' + '.join(x['badge'] for x in col15)}")
            extra = " · 按纪律不做多 BTC" if sym == "BTC" else ""
            lines.append(
                f"- **{sym}**：周线 `{wk.get('posPct', '--')}%` · 4H `{r4.get('posPct', '--')}%` · {dir_tag} · {entry_tag}{extra}。"
            )
            specs_4h.append(f"{sym}:4h")
            if col15:
                specs_15m.append(f"{sym}:15m")
        lines.append("")
        lines.append(f"[[CHARTS:{','.join(specs_4h)}]]")
        if specs_15m:
            lines.append(f"[[CHARTS:{','.join(specs_15m)}]]")
        lines.append("")

    # 三、美股内部赛道轮动（只看题材强弱，不展开个股）
    groups = sorted(thermo.get("groupStats") or [], key=lambda g: float(g.get("medianPct") or 0), reverse=True)
    lines += [
        "---",
        "",
        f"## 三、美股赛道轮动（哪些题材在上、哪些在下 · 截至 `{eq_date}`）",
        "",
        f"- **美股整体广度（`{tot_cnt}` 只赛道样本）**：**{up_cnt} 涨 / {dn_cnt} 跌**，中位数 **`{_fmt_pct(med_pct)}`**，均值 `{_fmt_pct(avg_pct)}`（近 1 年 252 个交易日排位前 `{thermo.get('extremePctRank', '--')}%`）。",
    ]
    if groups:
        g_by_id = {g["id"]: g for g in groups}
        cyber = g_by_id.get("cyber_edge")
        saas = g_by_id.get("saas_contrast")
        if cyber and saas:
            spread = round(float(cyber["medianPct"]) - float(saas["medianPct"]), 2)
            lines.append(
                f"- **核心主线对照（网安/边缘 vs 传统 SaaS）**：`{cyber.get('shortTitle', '3D 网安')}` 中位数 **`{_fmt_pct(cyber['medianPct'])}`** vs `{saas.get('shortTitle', '3E SaaS')}` 中位数 **`{_fmt_pct(saas['medianPct'])}`**（强弱差 **`{spread:+.2f}%`**）。"
            )
        up_themes = [g for g in groups if float(g.get("medianPct") or 0) > 0.1]
        dn_themes = [g for g in groups if float(g.get("medianPct") or 0) < -0.1]
        if up_themes:
            lines.append(
                "- **向上的题材**：" + "、".join(f"**{g.get('shortTitle', g['title'])}** (`{_fmt_pct(g['medianPct'])}`)" for g in up_themes) + "。"
            )
        if dn_themes:
            lines.append(
                "- **向下的题材**：" + "、".join(f"**{g.get('shortTitle', g['title'])}** (`{_fmt_pct(g['medianPct'])}`)" for g in reversed(dn_themes)) + "。"
            )
        lines += [
            "",
            "| 排名 | 赛道 | 昨日中位数 | 涨 / 跌 |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for idx, g in enumerate(groups, start=1):
            lines.append(
                f"| {idx} | **{g.get('shortTitle', g['title'])}** | `{_fmt_pct(g['medianPct'])}` | {g['upCount']} 涨 / {g['downCount']} 跌 |"
            )

    # 四、今日重点催化与执行底线
    lines += [
        "---",
        "",
        "## 四、今日重磅事件与执行底线",
        "",
    ]
    if today_events:
        for ev in today_events:
            lines.append(f"- **今日事件：{ev.get('title')}**（`{ev.get('time_label', '')}`）— {ev.get('note', '')}")
    else:
        lines.append("- 今日为常规美股交易日（`22:30–05:00 UTC+8`），无重大日内宏观数据。")

    if upcoming_events:
        near = [e for e in upcoming_events if (e.get("daysAway") or 99) <= 10][:3]
        if near:
            near_txt = "；".join(
                f"`{e.get('event_date')}`（{e.get('countdown')}）{e.get('title')}"
                for e in near
            )
            lines.append(f"- **未来 10 天关键日程**：{near_txt}。")

    lines.append(
        "- **执行底线**：4H 无方向不逆势强做；15m 无同向长影线/清晰形态保持等待；止盈止损锚定 1%–2% 节奏；重磅数据公布前不裸扛重仓。"
    )

    markdown = "\n".join(lines).strip() + "\n"
    return {
        "brief_date": today,
        "title": title,
        "summary": one_liner,
        "markdown": markdown,
    }


def build_briefing_charts_bundle(conn: sqlite3.Connection, specs: list[str], extended: bool = False) -> dict[str, Any]:
    """一次批量返回早报内嵌图表所需的 K 线、区间高低线、有效长影线/背离标注与 15m 计划位。"""
    out: dict[str, Any] = {}
    seen: set[str] = set()
    for raw in specs[:28]:
        token = raw.strip()
        if not token or ":" not in token or token in seen:
            continue
        seen.add(token)
        sym_raw, iv = token.split(":", 1)
        sym, _, label = market.normalize_symbol(sym_raw)
        iv = iv.strip().lower()
        if iv not in ("1wk", "1d", "4h", "15m", "5m"):
            continue
        try:
            data = market.get_candles(conn, sym, iv, force=False, allow_network=False, extended=extended)
            bars = data.get("candles") or []
        except market.MarketError:
            bars = []
            data = {}
        bars = bars[-260:] if len(bars) > 260 else bars
        win_n = 78 if iv == "1wk" else signals.VISIBLE_RANGE_BARS
        rng = signals.compute_visible_range(bars, window_bars=win_n) if bars else {}
        wicks = []
        fade = None
        plan = None
        if iv == "4h" and bars:
            w_list = signals.detect_wick_rejections(
                bars,
                window_bars=signals.VISIBLE_RANGE_BARS,
                recent_scan=12,
                bar_seconds=signals.INTERVAL_SECONDS["4h"],
            )[-3:]
            e_list = signals.detect_engulfing_reversals(
                bars,
                window_bars=signals.VISIBLE_RANGE_BARS,
                recent_scan=12,
                bar_seconds=signals.INTERVAL_SECONDS["4h"],
            )[-2:]
            wicks = sorted([*w_list, *e_list], key=lambda x: int(x["time"]))[-4:]
            fade = signals.detect_momentum_fade(
                bars,
                window_bars=signals.VISIBLE_RANGE_BARS,
                min_slope_1=0.10,
                bar_seconds=signals.INTERVAL_SECONDS["4h"],
            )
        elif iv == "15m" and bars:
            # 沿用 4H 方向过滤 15m 标注，保持与主屏/矩阵 100% 一致
            sig_info = signals.analyze_symbol_signals(conn, sym, extended=extended)
            wicks = (sig_info.get("wicks15m") or [])[-3:]
            f15 = sig_info.get("fade15m")
            if f15 and (sig_info.get("bias4h") is None or f15["bias"] == sig_info["bias4h"]):
                fade = f15
            m = mtf.build_mtf_analysis(conn, sym, side="auto", extended=extended)
            plan = m.get("plan")

        out[token] = {
            "key": token,
            "symbol": sym,
            "label": label,
            "interval": iv,
            "lastPrice": data.get("lastPrice"),
            "changePct": data.get("changePct"),
            "candles": bars,
            "range": rng,
            "wicks": wicks,
            "fade": fade,
            "plan": plan,
        }
    return {"ok": True, "charts": out}


def _normalize_briefing_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    machine_md = (d.get("machine_markdown") or d.get("markdown") or "").strip()
    human_md = (d.get("human_markdown") or "").strip()
    human_title = (d.get("human_title") or "").strip()
    d["machine_markdown"] = machine_md
    d["human_markdown"] = human_md
    d["human_title"] = human_title
    d["human_updated_at"] = d.get("human_updated_at") or ""
    d["has_human_version"] = bool(human_md)
    d["is_weekend"] = db.is_weekend_date(str(d.get("brief_date") or ""))
    return d


def get_or_create_briefing(
    conn: sqlite3.Connection,
    brief_date: str | None = None,
    *,
    regenerate: bool = False,
) -> dict[str, Any]:
    target = (brief_date or "").strip() or db.latest_trading_date_str()
    latest_td = db.latest_trading_date_str()
    row = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (target,)).fetchone()
    if row and not regenerate:
        norm = _normalize_briefing_row(row)
        if target != latest_td or int(row["edited_by_user"] or 0) == 1:
            return norm
        try:
            age_sec = (datetime.now(db.CN) - datetime.fromisoformat(row["updated_at"])).total_seconds()
            if age_sec < 900:
                return norm
        except Exception:
            pass

    if row and target != latest_td and not regenerate:
        return _normalize_briefing_row(row)

    # 周六/周日休市不自动落库生成早报，避免污染档案列表
    if not row and db.is_weekend_date(target) and not regenerate:
        return {
            "brief_date": target,
            "title": f"周末休市 · {target}",
            "summary": "周六/周日美股休市，系统仅在周一至周五自动生成早报与每日复盘。",
            "markdown": (
                f"# 周末休市 · {target}\n\n"
                f"> 周六/周日美股休市，系统仅在 **周一至周五** 自动生成每日早报与复盘。请点击左侧最近一个交易日（`{latest_td}`）或切换至 **「📊 每周迭代汇总」**。\n"
            ),
            "machine_markdown": (
                f"# 周末休市 · {target}\n\n"
                f"> 周六/周日美股休市，系统仅在 **周一至周五** 自动生成每日早报与复盘。请点击左侧最近一个交易日（`{latest_td}`）或切换至 **「📊 每周迭代汇总」**。\n"
            ),
            "human_title": "",
            "human_markdown": "",
            "human_updated_at": "",
            "has_human_version": False,
            "edited_by_user": 0,
            "updated_at": db.now_iso(),
            "is_weekend": True,
        }

    payload = build_daily_briefing_payload(conn, target)
    now = db.now_iso()
    conn.execute(
        """
        INSERT INTO daily_briefings (
            brief_date, title, summary, markdown, machine_markdown, edited_by_user, updated_at
        )
        VALUES (?, ?, ?, ?, ?, 0, ?)
        ON CONFLICT(brief_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            machine_markdown=excluded.machine_markdown,
            updated_at=excluded.updated_at
        """,
        (payload["brief_date"], payload["title"], payload["summary"], payload["markdown"], payload["markdown"], now),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (target,)).fetchone()
    return _normalize_briefing_row(fresh)


def save_briefing(conn: sqlite3.Connection, brief_date: str, title: str, markdown: str) -> dict[str, Any]:
    now = db.now_iso()
    clean_title = (title or f"Daily Market Write-up · {brief_date}").strip()
    clean_md = (markdown or "").strip()
    summary = ""
    for ln in clean_md.splitlines():
        s = ln.strip().lstrip(">").strip()
        if s and not s.startswith("#") and not s.startswith("|") and not s.startswith("---") and not s.startswith("[["):
            summary = s[:180]
            break
    prev = conn.execute("SELECT machine_markdown, markdown FROM daily_briefings WHERE brief_date=?", (brief_date,)).fetchone()
    machine_md = (prev["machine_markdown"] or prev["markdown"] or clean_md) if prev else clean_md
    conn.execute(
        """
        INSERT INTO daily_briefings (brief_date, title, summary, markdown, machine_markdown, edited_by_user, updated_at)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(brief_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            machine_markdown=CASE WHEN daily_briefings.machine_markdown='' THEN excluded.machine_markdown ELSE daily_briefings.machine_markdown END,
            edited_by_user=1,
            updated_at=excluded.updated_at
        """,
        (brief_date, clean_title, summary, clean_md, machine_md, now),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (brief_date,)).fetchone()
    return _normalize_briefing_row(fresh)


def save_human_briefing(
    conn: sqlite3.Connection,
    brief_date: str,
    human_title: str,
    human_markdown: str,
) -> dict[str, Any]:
    """保存人工调整版早报/交易计划，严格保留机器原版 machine_markdown 不被覆盖。"""
    target = (brief_date or "").strip() or db.latest_trading_date_str()
    row = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (target,)).fetchone()
    if not row:
        if db.is_weekend_date(target):
            now0 = db.now_iso()
            stub = f"# 周末人工计划 · {target}\n"
            conn.execute(
                """
                INSERT INTO daily_briefings (brief_date, title, summary, markdown, machine_markdown, edited_by_user, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (target, f"周末人工计划 · {target}", "手动记录", stub, stub, now0),
            )
            conn.commit()
        else:
            get_or_create_briefing(conn, target, regenerate=False)

    now = db.now_iso()
    clean_htitle = (human_title or f"人工调整计划 · {target}").strip()
    clean_hmd = (human_markdown or "").strip()
    conn.execute(
        """
        UPDATE daily_briefings
        SET human_title=?,
            human_markdown=?,
            human_updated_at=?,
            edited_by_user=CASE WHEN ? != '' THEN 1 ELSE edited_by_user END
        WHERE brief_date=?
        """,
        (clean_htitle, clean_hmd, now if clean_hmd else "", clean_hmd, target),
    )
    conn.commit()
    fresh = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (target,)).fetchone()
    return _normalize_briefing_row(fresh)


def list_briefings(conn: sqlite3.Connection, limit: int = 45) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT brief_date, title, summary, human_title, human_updated_at,
               CASE WHEN TRIM(human_markdown) != '' THEN 1 ELSE 0 END AS has_human_version,
               edited_by_user, updated_at
        FROM daily_briefings
        ORDER BY brief_date DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        {
            **dict(r),
            "has_human_version": bool(r["has_human_version"]),
        }
        for r in rows
    ]


class PdfExportUnavailableError(RuntimeError):
    """Raised when server-side WeasyPrint is not installed."""


def _build_safe_url_fetcher(weasyprint_mod: Any) -> Any:
    """仅允许 data: URI 内联图片，完全阻断 http/https/file 协议请求。"""
    if hasattr(weasyprint_mod, "URLFetcher"):
        return weasyprint_mod.URLFetcher(allowed_protocols={"data"})

    def _legacy_fetcher(url: str, timeout: int = 5, ssl_context: Any = None) -> dict[str, Any]:
        if isinstance(url, str) and re.match(r"^data:image/(png|jpeg|jpg|webp);base64,", url):
            return weasyprint_mod.default_url_fetcher(url, timeout=timeout, ssl_context=ssl_context)
        raise ValueError("Blocked non-data-image URL during PDF rendering")

    return _legacy_fetcher


def render_briefing_pdf(
    body_html: str,
    *,
    title: str = "Daily-Market-Writeup",
    dark_charts: bool = True,
) -> bytes:
    """将早报 HTML（含烘焙后的实盘 K 线 PNG）直接渲染为矢量中文 A4 PDF 字节流。"""
    try:
        import weasyprint  # type: ignore
    except ImportError as exc:
        raise PdfExportUnavailableError("WeasyPrint 未安装") from exc

    cleaned = re.sub(r"(?is)<(script|iframe|object|embed|style|link)[^>]*>.*?</\1>", "", body_html or "")
    cleaned = re.sub(r"(?is)<(script|iframe|object|embed|link)[^>]*/?>", "", cleaned)
    safe_title = html_lib.escape((title or "Daily-Market-Writeup").strip()[:120])

    card_bg = "#0f141c" if dark_charts else "#ffffff"
    card_head_bg = "#161b22" if dark_charts else "#f8fafc"
    card_title_clr = "#f8fafc" if dark_charts else "#0f172a"
    card_sub_clr = "#cbd5e1" if dark_charts else "#475569"
    card_border = "#334155" if dark_charts else "#cbd5e1"

    doc_html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{safe_title}</title>
<style>
  @page {{
    size: A4;
    margin: 13mm 11mm 14mm 11mm;
    @bottom-center {{
      content: "{safe_title}  ·  Page " counter(page) " / " counter(pages);
      font-family: "Noto Sans CJK SC", "PingFang SC", sans-serif;
      font-size: 7.8pt;
      color: #64748b;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: "Noto Sans CJK SC", "Noto Sans SC", "PingFang SC", -apple-system, sans-serif;
    font-size: 9.4pt;
    line-height: 1.58;
    color: #0f172a;
    background: #ffffff;
  }}
  h1 {{
    font-size: 16pt;
    line-height: 1.3;
    margin: 0 0 8px 0;
    color: #0f172a;
    break-after: avoid;
    page-break-after: avoid;
  }}
  h2 {{
    font-size: 12pt;
    margin: 15px 0 7px 0;
    padding-bottom: 4px;
    border-bottom: 1px solid #cbd5e1;
    color: #0f172a;
    break-after: avoid;
    page-break-after: avoid;
  }}
  h3 {{
    font-size: 10.2pt;
    margin: 11px 0 5px 0;
    color: #1e293b;
    break-after: avoid;
    page-break-after: avoid;
  }}
  p {{ margin: 5px 0 7px 0; }}
  hr {{ border: 0; border-top: 1px solid #e2e8f0; margin: 12px 0; }}
  blockquote {{
    margin: 6px 0 10px 0;
    padding: 7px 11px;
    border-left: 3px solid #2563eb;
    background: #f8fafc;
    border-radius: 0 6px 6px 0;
    font-size: 8.8pt;
    color: #334155;
    break-inside: avoid;
  }}
  ul, ol {{ margin: 5px 0 9px 0; padding-left: 17px; }}
  li {{ margin-bottom: 4px; }}
  code {{
    font-family: "DejaVu Sans Mono", "Menlo", monospace;
    font-size: 8.3pt;
    padding: 1px 4px;
    border-radius: 4px;
    background: #f1f5f9;
    border: 0.6pt solid #cbd5e1;
    color: #0f172a;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 7px 0 11px 0;
    font-size: 8.3pt;
    break-inside: avoid;
  }}
  tr {{ break-inside: avoid; }}
  th, td {{
    padding: 4.5px 6.5px;
    border: 0.6pt solid #cbd5e1;
    text-align: left;
    vertical-align: top;
  }}
  th {{
    background: #f1f5f9;
    font-weight: 700;
    color: #0f172a;
    white-space: nowrap;
  }}
  li.bf-callout {{
    list-style: none;
    margin: 7px 0 9px -17px;
    padding: 7px 10px;
    border-radius: 6px;
    background: #eff6ff;
    border: 0.7pt solid #93c5fd;
    border-left: 3.5px solid #2563eb;
    break-inside: avoid;
  }}
  li.bf-callout.tone-tight {{
    background: #fef2f2;
    border-color: #fca5a5;
    border-left-color: #dc2626;
  }}
  li.bf-callout.tone-ease {{
    background: #f0fdf4;
    border-color: #86efac;
    border-left-color: #16a34a;
  }}
  .hl-tight, .hl-ease, .hl-warn {{
    display: inline;
    padding: 0.5px 4.5px;
    border-radius: 3.5px;
    font-weight: 700;
  }}
  .hl-tight {{ background: #fee2e2; color: #b91c1c; }}
  .hl-ease  {{ background: #dcfce7; color: #15803d; }}
  .hl-warn  {{ background: #fef3c7; color: #b45309; }}

  .bf-chart-grid {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    margin: 7px 0 11px 0;
    break-inside: avoid;
  }}
  .bf-chart-card {{
    border: 0.7pt solid {card_border};
    border-radius: 7px;
    background: {card_bg};
    overflow: hidden;
    margin-bottom: 6px;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .bf-chart-grid.cols-1 .bf-chart-card {{ width: 100%; }}
  .bf-chart-grid.cols-2 .bf-chart-card {{ width: 49.2%; }}
  .bf-chart-grid.cols-3 .bf-chart-card {{ width: 32.4%; }}
  .bf-chart-head {{
    padding: 4.5px 7px;
    background: {card_head_bg};
    border-bottom: 0.6pt solid {card_border};
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .bf-chart-title {{
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 8pt;
    font-weight: 700;
    color: {card_title_clr};
  }}
  .bf-chart-sub {{
    font-family: "DejaVu Sans Mono", monospace;
    font-size: 7.3pt;
    color: {card_sub_clr};
  }}
  .bf-chart-acts, .bf-chart-canvas {{ display: none !important; }}
  .bf-print-img {{
    display: block;
    width: 100%;
    height: auto;
  }}
  .rl-kpi-grid {{
    display: flex;
    justify-content: space-between;
    gap: 6px;
    margin: 6px 0 10px 0;
    break-inside: avoid;
  }}
  .rl-kpi {{
    flex: 1;
    border: 0.6pt solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 8px;
    background: #f8fafc;
  }}
  .rl-kpi span {{ display: block; font-size: 7.5pt; color: #64748b; }}
  .rl-kpi strong {{ display: block; font-size: 11.5pt; color: #0f172a; margin: 2px 0; }}
  .rl-kpi.pos strong {{ color: #15803d; }}
  .rl-kpi.neg strong {{ color: #b91c1c; }}
  .rl-kpi small {{ display: block; font-size: 7pt; color: #64748b; }}
  .rl-table-wrap {{ margin: 6px 0 12px 0; }}
  .rl-table {{ font-size: 7.2pt; }}
  .rl-table th, .rl-table td {{ padding: 3px 4px; }}
  .rl-out.win {{ background: #dcfce7; color: #15803d; padding: 1px 3px; border-radius: 3px; font-weight: 700; }}
  .rl-out.loss {{ background: #fee2e2; color: #b91c1c; padding: 1px 3px; border-radius: 3px; font-weight: 700; }}
  .rl-dir.sell {{ background: #fee2e2; color: #b91c1c; padding: 1px 3px; border-radius: 3px; font-weight: 700; }}
  .rl-dir.buy {{ background: #dcfce7; color: #15803d; padding: 1px 3px; border-radius: 3px; font-weight: 700; }}
  .rl-vbtn {{ display: none; }}
</style>
</head>
<body>
{cleaned}
</body>
</html>"""
    return weasyprint.HTML(string=doc_html, url_fetcher=_build_safe_url_fetcher(weasyprint)).write_pdf()
