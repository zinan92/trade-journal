"""每日市场早报 / Newsletter 生成器（严格遵循交易员个人四级别嵌套与 9 大赛道分化框架）。

特点：
- 完全基于 SQLite 实时行情、8 大宏观资产 4H/15M 信号矩阵、9 大赛道中位数与 VIX/全球宏观晴雨表生成，零虚构数字。
- 既可在前端「📰 每日早报」直接阅读与存档按日期翻阅，也可一键复制为 Markdown 直接发布为 Daily Newsletter。
- 同时内置「📖 交易逻辑手册（Playbook）」供前端随时核对方法论。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from . import db, morning, signals

PLAYBOOK_MARKDOWN = """# 个人交易系统与赛道逻辑手册（Trading Playbook）

## 一、四级别嵌套交易逻辑（1W → 4H → 15M → 5M）

1. **周线（1W）= 静态大背景（Life Background）**
   - 标出周线最高点与最低点，定义超大 Range；看大高位还是大低位（下方/上方还剩多少空间），并判断当前是**强趋势**还是已回到**震荡行情**。
   - **不需要每天重算**，除非价格逼近边界或出现强势突破/跌破才更新；日常只需知道周线区间百分比即可。

2. **4 小时线（4H）= 主战场 Range + 定方向（Bias）**
   - 以图表默认可见 K 线的高低点定义活跃 Range（所见即所算）。在大环境不支持超级牛市时，4H 到高位（尤其叠加周线高位）大概率向下调整。
   - **定方向的 3 个核心抓手**：
     - **非对称长影线回收**：区间高位/双顶留长上影线 → 偏空定调；低位/双底留长下影线 → 偏多定调。
     - **动能背离（两种）**：① **MACD 顶/底背离**；② **斜率衰减（球体运动）**——上涨第一波陡、第二波缓、第三波走平却创新高是极佳反转点；底部弧形底大概率迎来较大反弹。
     - **过滤与失效铁律**：上下对称十字星无意义；一旦后续 K 线突破旧上影线高点（或跌破旧下影线低点），旧信号**立即作废**；若 4H 走出清晰向上突破结构（如头肩底突破），即不再看空。

3. **15 分钟（15M）& 5 分钟（5M）= 看结构 + 精准入场**
   - 只看清晰经典形态：**双底/双顶、W 底/W 顶、头肩底/头肩顶、N 字形**（不管下降趋势线突破）；看不出就不强标。
   - **精准扳机**：4H 定好方向后，等 15m 再次回到关键区间并留出同向长影线作为 Entry。
   - **止盈止损节奏**：以 **1%–2%（约 2%）** 为主，不画过宽、需多日才能到达的目标。

---

## 二、全球资本市场与板块分化逻辑

- **Step 1 · 全球宏观与 8 大跨资产**：`SPX / DJI / NDX / GOLD / SILVER / WTI / BTC / ETH`（4H × 15M 双列盯盘）+ 全球宏观晴雨表（美元指数 `DXY`、美债 10Y `US10Y`、美元/日元 `USDJPY`、上证、日经、韩国 KOSPI、恒生）。**BTC 专项风控**：考虑长尾风险，不做多 BTC。
- **Step 2 · 代表性板块 / 风格 ETF**：`SMH / QQQ / BUG / IGV / XBI / XLV / UFO / URA / DRAM / EWY / SCHD`。
- **Step 3 · 9 大细分赛道（3A–3I）**：
  - **AI 利好**：算力芯片与设备（`3A`，纯大模型仅计 `Anthropic`）、存储 HBM 与光通信（`3B`）、能源/核电/液冷散热（`3C`）、**网络安全 & 边缘网络**（`3D`：`PANW / CRWD / NET / ZS`，Cloudflare 受益于 AI 边缘流量与安全）。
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


def build_daily_briefing_payload(conn: sqlite3.Connection, brief_date: str | None = None) -> dict[str, Any]:
    """基于实时数据库行情、9 大赛道与 8 资产 4H/15M 矩阵生成当日 Market Write-up。"""
    today = brief_date or db.today_str()
    summary = morning.build_morning_summary(conn, force=False, allow_network=False)
    radar = signals.scan_core_signals(conn, extended=False)

    vix = summary.get("vix") or {}
    thermo = summary.get("thermometer") or {}
    macro = summary.get("globalMacro") or []
    cats = summary.get("catalysts") or {}
    matrix = radar.get("matrix") or []
    by_sym = radar.get("bySymbol") or {}

    # 1. 核心定调：判断今天市场是高位承压/反弹/分化/事件前蓄势
    vix_px = vix.get("price")
    vix_day = vix.get("dayPct")
    vix_sq = vix.get("squeezeRatio")
    vix_state = vix.get("state") or "normal"
    med_pct = thermo.get("medianPct")
    avg_pct = thermo.get("meanPct")
    up_cnt = thermo.get("upCount", 0)
    dn_cnt = thermo.get("downCount", 0)
    tot_cnt = thermo.get("totalCount", 0)
    eq_date = thermo.get("latestDate") or today

    # 统计美股指数 4H 位置与方向
    spx_row = next((r for r in matrix if r["symbol"] == "SPX"), {})
    ndx_row = next((r for r in matrix if r["symbol"] == "NDX"), {})
    spx_pos = spx_row.get("pos4h")
    ndx_pos = ndx_row.get("pos4h")
    eq_high_press = (
        (spx_row.get("bias4h") == "short" or ndx_row.get("bias4h") == "short")
        and ((spx_pos or 0) >= 70 or (ndx_pos or 0) >= 70)
    )
    eq_low_bounce = (
        (spx_row.get("bias4h") == "long" or ndx_row.get("bias4h") == "long")
        and ((spx_pos or 100) <= 35 or (ndx_pos or 100) <= 35)
    )

    today_events = cats.get("todayEvents") or []
    upcoming_events = cats.get("upcomingEvents") or []

    if eq_high_press:
        regime_call = "大盘处于 4H 区间高位且出现长上影/背离承压，属「高位防回撤」而非盲目追高窗口"
    elif eq_low_bounce:
        regime_call = "大盘在 4H 区间低位出现承接信号，优先按「低位反弹/企稳」观察 15m 同向扳机"
    elif (med_pct or 0) >= 1.5:
        regime_call = "美股昨日普涨偏强，但需结合 4H 位置防止高位接盘，看赛道结构分化"
    elif (med_pct or 0) <= -1.5:
        regime_call = "美股昨日承压普跌，关注 4H 下沿是否出现长下影回收，不见结构不接飞刀"
    else:
        regime_call = "大盘整体偏震荡分化，按 4H 区间边界与赛道强弱做结构性应对"

    if today_events:
        ev_titles = "、".join(e.get("title", "") for e in today_events[:2])
        headline_tag = f"重点事件日（{ev_titles}）"
    elif vix_state == "compression":
        headline_tag = f"VIX {vix_px} 低波冰点蓄势"
    elif vix_state == "expansion":
        headline_tag = f"VIX {vix_px} 波动放大警戒"
    else:
        headline_tag = f"VIX {vix_px or '--'} 常规波动"

    title = f"Daily Market Write-up · {today}｜{headline_tag}"
    one_liner = (
        f"昨日美股自选池（{eq_date}，{tot_cnt} 只）{up_cnt} 涨 / {dn_cnt} 跌，中位数 {_fmt_pct(med_pct)}；"
        f"VIX 报 {vix_px or '--'}（日 {_fmt_pct(vix_day)}，压缩比 {vix_sq or '--'}×）。{regime_call}。"
    )

    lines: list[str] = [
        f"# {title}",
        "",
        f"> **更新时间（UTC+8）**：{db.now_iso().replace('T', ' ')[:19]} ｜ **行情同步**：{radar.get('latestSyncCn', '--')}（最新 15m：{radar.get('latest15mBarCn', '--')}）",
        f"> **核心定调**：{one_liner}",
        "",
        "---",
        "",
        "## 一、今日市场环境（VIX + 全球宏观晴雨表）",
        "",
        f"- **波动率中枢（VIX）**：现报 **`{vix_px or '--'}`**（日 `{_fmt_pct(vix_day)}` · 5 日 `{_fmt_pct(vix.get('weekPct'))}` · 60 日分位 `{vix.get('percentile60d', '--')}%` · 压缩比 `{vix_sq or '--'}×`）— {vix.get('stateLabel', '常规波动')}。",
    ]

    # 全球利率汇率 + 亚太市场
    rates = [m for m in macro if m.get("group") == "宏观利率" and m.get("available")]
    asia = [m for m in macro if m.get("group") == "亚太市场" and m.get("available")]
    if rates:
        rate_str = " · ".join(
            f"**{m['name']}** `{_fmt_px(m['lastPrice'], m['unit'])}` (`{_fmt_pct(m['changePct'])}`)"
            for m in rates
        )
        lines.append(f"- **美元与利率锚**：{rate_str}")
    if asia:
        asia_str = " · ".join(
            f"**{m['name']}** `{_fmt_px(m['lastPrice'])}` (`{_fmt_pct(m['changePct'])}`)"
            for m in asia
        )
        asia_down = sum(1 for m in asia if (m.get("changePct") or 0) < -0.1)
        asia_up = sum(1 for m in asia if (m.get("changePct") or 0) > 0.1)
        asia_tone = "亚太普跌、外围风险偏好偏谨慎" if asia_down >= 3 else ("亚太普涨、风险偏好回暖" if asia_up >= 3 else "亚太涨跌分化")
        lines.append(f"- **亚太资本市场**：{asia_str}（{asia_tone}）。")

    if thermo.get("rarityHeadline"):
        lines.append(
            f"- **昨日美股广度（截至 `{eq_date}`）**：自选池 `{tot_cnt}` 只 **{up_cnt} 涨 / {dn_cnt} 跌**，中位数 **`{_fmt_pct(med_pct)}`**、均值 `{_fmt_pct(avg_pct)}` — {thermo['rarityHeadline']}。"
        )

    lines += [
        "",
        "---",
        "",
        "## 二、8 大宏观资产结构拆解（1W 背景 → 4H 定方向 → 15M 入场点）",
        "",
        "| 资产 | 1W 静态背景 | 4H 位置 | 4H 定方向 | 15M 入场点 | 当前动作 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for row in matrix:
        sym = row["symbol"]
        info = by_sym.get(sym) or {}
        wk = info.get("wkBg") or {}
        wk_txt = f"{wk.get('posPct', '--')}%（距底 {wk.get('distLowPct', '--')}%）" if wk.get("posPct") is not None else "--"
        pos4 = f"{row['pos4h']}%" if row.get("pos4h") is not None else "--"
        c4 = " / ".join(x["badge"] for x in (row.get("col4h") or [])) or "—"
        c15 = " / ".join(x["badge"] for x in (row.get("col15m") or [])) or (row.get("waitHint") or "—")

        if sym == "BTC":
            action = "按纪律回避（不做多 BTC 长尾风险）"
        elif row.get("col4h") and row.get("col15m"):
            dir_cn = "做空" if row.get("bias4h") == "short" else "做多"
            action = f"🎯 4H+15M 同向共振，紧止损评估{dir_cn}"
        elif row.get("col4h") and not row.get("col15m"):
            action = f"有 4H 定调，{row.get('waitHint') or '耐心等 15m 同向影线'}"
        elif not row.get("col4h") and row.get("col15m"):
            action = "仅 15m 异动（无 4H 定调，轻看/防逆势）"
        else:
            action = "无清晰信号，观望（Do Nothing）"
        lines.append(f"| **{sym}** | {wk_txt} | {pos4} | {c4} | {c15} | {action} |")

    # 三、昨日美股 9 大赛道分化（核心 AI 利好 vs SaaS 利空对照）
    groups = sorted(thermo.get("groupStats") or [], key=lambda g: float(g.get("medianPct") or 0), reverse=True)
    lines += [
        "",
        "---",
        "",
        f"## 三、昨日美股 9 大赛道轮动与 AI 产业链分化（截至 `{eq_date}`）",
        "",
    ]
    if groups:
        g_by_id = {g["id"]: g for g in groups}
        cyber = g_by_id.get("cyber_edge")
        saas = g_by_id.get("saas_contrast")
        if cyber and saas:
            spread = round(float(cyber["medianPct"]) - float(saas["medianPct"]), 2)
            lines.append(
                f"- **核心主线验证（网安/边缘 vs 传统 SaaS）**：`{cyber.get('shortTitle', '3D 网安')}` 中位数 **`{_fmt_pct(cyber['medianPct'])}`** vs `{saas.get('shortTitle', '3E SaaS')}` 中位数 **`{_fmt_pct(saas['medianPct'])}`**（强弱差 **`{spread:+.2f}%`**）。"
            )
        top_g = groups[0]
        bot_g = groups[-1]
        lines.append(
            f"- **领涨 / 领跌赛道**：最强 **`{top_g.get('shortTitle', top_g['title'])}`** (`{_fmt_pct(top_g['medianPct'])}`，{top_g['upCount']}涨/{top_g['downCount']}跌) ｜ 最弱 **`{bot_g.get('shortTitle', bot_g['title'])}`** (`{_fmt_pct(bot_g['medianPct'])}`，{bot_g['upCount']}涨/{bot_g['downCount']}跌)。"
        )
        lines += [
            "",
            "| 排名 | 赛道 | 昨日中位数 | 涨 / 跌家数 |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for idx, g in enumerate(groups, start=1):
            lines.append(
                f"| {idx} | **{g.get('shortTitle', g['title'])}** | `{_fmt_pct(g['medianPct'])}` | {g['upCount']} 涨 / {g['downCount']} 跌 |"
            )

        gainers = thermo.get("topGainers") or []
        losers = thermo.get("topLosers") or []
        if gainers or losers:
            g_txt = "、".join(f"`{m['symbol']}` {_fmt_pct(m['pct'])}" for m in gainers[:4])
            l_txt = "、".join(f"`{m['symbol']}` {_fmt_pct(m['pct'])}" for m in losers[:4])
            lines.append("")
            lines.append(f"- **个股极端波动**：领涨 {g_txt} ｜ 领跌 {l_txt}。")

    # 四、今日重点催化与风控纪律
    lines += [
        "",
        "---",
        "",
        "## 四、今日重磅催化与交易纪律",
        "",
    ]
    if today_events:
        for ev in today_events:
            lines.append(
                f"- **🔥 今日重磅：{ev.get('title')}**（`{ev.get('time_label', '')}`）— {ev.get('note', '')}"
            )
    else:
        lines.append("- 今日常规美股交易日（`22:30–05:00 UTC+8`），无重大日内宏观数据公布。")

    if upcoming_events:
        near = [e for e in upcoming_events if (e.get("daysAway") or 99) <= 10][:3]
        if near:
            near_txt = "；".join(
                f"`{e.get('event_date')}`（{e.get('countdown')}）{e.get('title')}"
                for e in near
            )
            lines.append(f"- **未来 10 天关键节点**：{near_txt}。")

    lines += [
        "- **执行底线**：4H 没定方向不逆势硬做，15m 没出同向长影线/清晰形态不提前猜顶底；单笔止盈止损锚定 **1%–2%** 节奏；重磅数据公布前不裸扛重仓。",
    ]

    markdown = "\n".join(lines).strip() + "\n"
    return {
        "brief_date": today,
        "title": title,
        "summary": one_liner,
        "markdown": markdown,
    }


def get_or_create_briefing(
    conn: sqlite3.Connection,
    brief_date: str | None = None,
    *,
    regenerate: bool = False,
) -> dict[str, Any]:
    target = brief_date or db.today_str()
    today = db.today_str()
    row = conn.execute("SELECT * FROM daily_briefings WHERE brief_date=?", (target,)).fetchone()
    if row and not regenerate:
        # 如果是历史日期，或者已被用户手动编辑过，直接返回存档
        if target != today or int(row["edited_by_user"] or 0) == 1:
            return dict(row)
        # 如果是今天的自动生成版且 15 分钟内更新过，直接返回缓存；否则用最新行情自动刷新
        try:
            age_sec = (datetime.now(db.CN) - datetime.fromisoformat(row["updated_at"])).total_seconds()
            if age_sec < 900:
                return dict(row)
        except Exception:
            pass

    if row and target != today and not regenerate:
        return dict(row)

    payload = build_daily_briefing_payload(conn, target)
    now = db.now_iso()
    conn.execute(
        """
        INSERT INTO daily_briefings (brief_date, title, summary, markdown, edited_by_user, updated_at)
        VALUES (?, ?, ?, ?, 0, ?)
        ON CONFLICT(brief_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            edited_by_user=0,
            updated_at=excluded.updated_at
        """,
        (payload["brief_date"], payload["title"], payload["summary"], payload["markdown"], now),
    )
    conn.commit()
    return {
        **payload,
        "edited_by_user": 0,
        "updated_at": now,
    }


def save_briefing(conn: sqlite3.Connection, brief_date: str, title: str, markdown: str) -> dict[str, Any]:
    now = db.now_iso()
    clean_title = (title or f"Daily Market Write-up · {brief_date}").strip()
    clean_md = (markdown or "").strip()
    # 取第一段非标题行作摘要
    summary = ""
    for ln in clean_md.splitlines():
        s = ln.strip().lstrip(">").strip()
        if s and not s.startswith("#") and not s.startswith("|") and not s.startswith("---"):
            summary = s[:180]
            break
    conn.execute(
        """
        INSERT INTO daily_briefings (brief_date, title, summary, markdown, edited_by_user, updated_at)
        VALUES (?, ?, ?, ?, 1, ?)
        ON CONFLICT(brief_date) DO UPDATE SET
            title=excluded.title,
            summary=excluded.summary,
            markdown=excluded.markdown,
            edited_by_user=1,
            updated_at=excluded.updated_at
        """,
        (brief_date, clean_title, summary, clean_md, now),
    )
    conn.commit()
    return {
        "brief_date": brief_date,
        "title": clean_title,
        "summary": summary,
        "markdown": clean_md,
        "edited_by_user": 1,
        "updated_at": now,
    }


def list_briefings(conn: sqlite3.Connection, limit: int = 45) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT brief_date, title, summary, edited_by_user, updated_at FROM daily_briefings ORDER BY brief_date DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
