"""Trade Journal 自动化测试：Slash 命令解析、CSV 导入 SQLite 缓存、复盘 CRUD、K 线打点、规则与截图上传。"""
from __future__ import annotations

import base64
from pathlib import Path

from fastapi.testclient import TestClient

from trade_journal import app as app_mod, market


def test_slash_command_parser() -> None:
    p1 = market.parse_slash_command("/SPX")
    assert p1["action"] == "chart" and p1["symbol"] == "SPX" and p1["yahooSymbol"] == "^GSPC" and p1["interval"] == "15m"

    p2 = market.parse_slash_command("/QQQ 1h")
    assert p2["symbol"] == "QQQ" and p2["interval"] == "1h"

    p3 = market.parse_slash_command("/btc 4h")
    assert p3["symbol"] == "BTC" and p3["yahooSymbol"] == "BTC-USD" and p3["interval"] == "4h"

    p4 = market.parse_slash_command("/tv")
    assert p4["action"] == "tv"


def test_journal_crud_csv_cache_markers_and_attachments(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_data"))
    client = TestClient(app_mod.create_app(tmp_path / "tj_data" / "journal.db"))

    # 1. CSV 导入自定义 K 线到本地 SQLite 并命中缓存读取
    csv_body = (
        "time,open,high,low,close,volume\n"
        "2026-11-20 09:30:00,7250,7265,7242,7260,12000\n"
        "2026-11-20 09:45:00,7260,7278,7255,7274,15400\n"
        "2026-11-20 10:00:00,7274,7290,7268,7285,18200\n"
    )
    imp = client.post("/api/candles/import-csv", json={"symbol": "SPX", "interval": "15m", "csv_text": csv_body})
    assert imp.status_code == 200
    assert imp.json()["barCount"] == 3

    ch = client.get("/api/candles?symbol=SPX&interval=15m")
    assert ch.status_code == 200
    cdata = ch.json()
    assert cdata["symbol"] == "SPX" and cdata["barCount"] == 3 and cdata["source"] == "cache"

    # 2. 创建复盘日记 + K 线打 Should have done 锚点 + 写入规则
    ce = client.post(
        "/api/entries",
        json={
            "symbol": "SPX",
            "interval": "15m",
            "title": "SPX 开盘回踩踩空复盘",
            "outcome": "missed",
            "bias_tags": ["怕回撤", "踏空犹豫"],
            "did_right_note": "盘前画清了支撑位，没有在开盘第一根追高。",
            "should_have_note": "09:45 回踩 EMA20 时信号很干净，但犹豫没进。",
            "takeaway_note": "信号确认且风险小于 0.5R 时直接按计划执行。",
        },
    )
    assert ce.status_code == 200
    assert "没有在开盘第一根追高" in ce.json()["entry"]["did_right_note"]
    eid = ce.json()["entry"]["id"]

    mk = client.post(
        f"/api/entries/{eid}/markers",
        json={"kind": "missed", "ts": cdata["candles"][1]["time"], "price": 7274.0, "note": "该进没进"},
    )
    assert mk.status_code == 200
    assert mk.json()["stats"]["markers"]["missed"] == 1

    rule = client.post("/api/rules", json={"entry_id": eid, "symbol": "SPX", "rule_text": "信号确认且风险<=0.5R直接进场"})
    assert rule.status_code == 200
    rid = rule.json()["rule"]["id"]
    hit = client.post(f"/api/rules/{rid}/hit")
    assert hit.status_code == 200 and hit.json()["rule"]["hit_count"] == 2

    # 3. 粘贴截图上传与静态读取
    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKEPNG").decode()
    att = client.post(f"/api/entries/{eid}/attachments", json={"data_url": f"data:image/png;base64,{png_b64}"})
    assert att.status_code == 200
    img_url = att.json()["entry"]["attachments"][0]["url"]
    img_get = client.get(img_url)
    assert img_get.status_code == 200 and img_get.content.startswith(b"\x89PNG")


def test_volatility_radar_detects_extreme_day(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, radar

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_radar"))
    conn = db.connect(tmp_path / "tj_radar" / "journal.db")
    db.init_db(conn)

    # 构造 30 天常规 ~1% 波动 + 最后一天暴涨 +12% 的极端大机会日
    bars = []
    px = 100.0
    for i in range(30):
        chg = 1.005 if i % 2 == 0 else 0.995
        if i == 29:
            chg = 1.12
        nxt = round(px * chg, 2)
        bars.append({"time": 1700000000 + i * 86400, "open": px, "high": max(px, nxt), "low": min(px, nxt), "close": nxt, "volume": 1000})
        px = nxt

    market.save_candles(conn, "NVDA", "1d", bars)
    market.save_candles(conn, "NDX", "1d", bars)
    rad = radar.scan_volatility_radar(conn, symbols=["NVDA", "NDX"], force=False)
    assert rad["regime"] == "extreme"
    assert rad["extremeCount"] == 2
    assert rad["items"][0]["peakSigma"] >= 5.0
    assert "大机会日" in rad["openingQuestion"]


def test_volatility_radar_detects_vix_compression_squeeze(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, radar

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_sq"))
    conn = db.connect(tmp_path / "tj_sq" / "journal.db")
    db.init_db(conn)

    # 构造前 25 天 VIX 在 18–22 震荡，最近 5 天压到 12.8–13.1 冰点收窄
    vix_bars = []
    for i in range(30):
        px = 19.5 + (1.5 if i % 2 == 0 else -1.5) if i < 25 else 13.0 - (i - 25) * 0.05
        vix_bars.append({"time": 1700000000 + i * 86400, "open": px, "high": px + 0.4, "low": px - 0.3, "close": round(px, 2), "volume": 0})
    market.save_candles(conn, "VIX", "1d", vix_bars)

    rad = radar.scan_volatility_radar(conn, symbols=["VIX"], force=False)
    assert rad["regime"] == "squeeze"
    assert rad["vix"]["state"] == "compression"
    assert rad["vix"]["percentile60d"] <= 15.0
    assert "收窄" in rad["openingQuestion"]


def test_morning_desk_thermometer_and_daily_plan_signoff(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, morning

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_morning"))
    db_file = tmp_path / "tj_morning" / "journal.db"
    conn = db.connect(db_file)
    db.init_db(conn)

    # 校验新增别名标准化
    assert market.normalize_symbol("海力士")[1] == "000660.KS"
    assert market.normalize_symbol("白银")[1] == "SI=F"
    assert market.normalize_symbol("WTI")[1] == "CL=F"
    assert market.normalize_symbol("CBRS")[0] == "CBRS"
    assert market.normalize_symbol("ANT")[0] == "ANT"
    assert market.normalize_symbol("DRAM")[0] == "DRAM"
    assert market.normalize_symbol("EUV")[0] == "EUV"
    assert market.normalize_symbol("BUG")[0] == "BUG"
    assert market.normalize_symbol("PANW")[0] == "PANW"
    assert market.normalize_symbol("NET")[0] == "NET"
    assert market.normalize_symbol("SPCX")[0] == "SPCX"
    assert market.normalize_symbol("FIG")[0] == "FIG"
    assert market.normalize_symbol("LLY")[0] == "LLY"

    # 构造 40 个交易日：前 39 天窄幅 ±0.5%，最后一天全部暴跌 -5.5%（验证 1 年罕见度 = 1 天）
    pool = ["NVDA", "AMD", "MU", "COHR", "AAPL", "TSLA"]
    for idx, sym in enumerate(pool):
        bars = []
        px = 100.0 + idx * 10
        for d in range(40):
            if d == 39:
                chg = 0.945 - idx * 0.002  # -5.5% ~ -6.5%
            else:
                chg = 1.004 if (d + idx) % 2 == 0 else 0.996
            nxt = round(px * chg, 2)
            bars.append({"time": 1760000000 + d * 86400, "open": px, "high": max(px, nxt), "low": min(px, nxt), "close": nxt, "volume": 1000})
            px = nxt
        market.save_candles(conn, sym, "1d", bars)
        market.save_candles(conn, sym, "1wk", bars[-10:])

    # VIX 高位 27.5
    vix_bars = [
        {"time": 1760000000 + d * 86400, "open": 16.0, "high": 16.5, "low": 15.5, "close": 16.0 if d < 39 else 27.5, "volume": 0}
        for d in range(40)
    ]
    market.save_candles(conn, "VIX", "1d", vix_bars)

    summary = morning.build_morning_summary(conn, force=False, allow_network=False)
    thermo = summary["thermometer"]
    assert thermo["totalCount"] == 6
    assert thermo["downCount"] == 6
    assert thermo["medianPct"] <= -5.5
    assert thermo["extremeDaysInYear"] == 1
    assert thermo["severity"] == "extreme"
    assert summary["vix"]["state"] == "expansion"

    charts = morning.build_morning_charts(conn, interval="1wk", force=False, allow_network=False)
    assert charts["interval"] == "1wk"
    assert len(charts["sections"]) == len(morning.MORNING_SECTIONS)
    assert len(charts["sections"]) == 11

    # 校验每日 30 秒计划签字 + 睡前闭环写入复盘日记
    client = TestClient(app_mod.create_app(db_file))
    sign_res = client.post(
        "/api/plans/today",
        json={"stance": "do_nothing", "plan_note": "全盘周线承压，今日空仓观望", "sign_morning": True},
    )
    assert sign_res.status_code == 200
    assert sign_res.json()["plan"]["is_signed"] is True
    assert sign_res.json()["streak"]["streak"] == 1

    ev_res = client.post(
        "/api/plans/today",
        json={
            "stance": "do_nothing",
            "plan_followed": "yes",
            "evening_review": "完美管住手没有乱接飞刀",
            "commit_evening": True,
        },
    )
    assert ev_res.status_code == 200
    assert ev_res.json()["plan"]["is_reviewed"] is True
    assert ev_res.json()["entry"] is not None
    assert "Do Nothing" in ev_res.json()["entry"]["title"]

    # 校验 3 步盘前计划 + 市场快照 + 月度 Daily Package 日历接口
    step_res = client.post(
        "/api/plans/today",
        json={
            "plan_date": "2026-11-26",
            "step1_note": "标普周线回踩 EMA50，大盘震荡偏弱",
            "step2_note": "SMH 领跌、XLV 防御走强",
            "step3_note": "今日 Do Nothing，等 NVDA 15m 企稳",
            "market_snapshot": {"vixPrice": 28.3, "medianPct": -1.18, "extremeDaysInYear": 65, "tradingDaysInYear": 252},
        },
    )
    assert step_res.status_code == 200
    assert step_res.json()["plan"]["has_plan"] is True
    assert "EMA50" in step_res.json()["plan"]["step1_note"]

    cal_res = client.get("/api/calendar?month=2026-11")
    assert cal_res.status_code == 200
    day26 = cal_res.json()["days"]["2026-11-26"]
    assert day26["hasPlan"] is True
    assert day26["marketSnapshot"]["vixPrice"] == 28.3

    pkg_res = client.get("/api/packages/2026-11-26")
    assert pkg_res.status_code == 200
    assert "Do Nothing" in pkg_res.json()["plan"]["step3_note"]


def test_normalize_dedupes_intraday_and_daily_live_ticks(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_dedupe"))
    conn = db.connect(tmp_path / "tj_dedupe" / "journal.db")
    db.init_db(conn)

    # 模拟 GOLD 日线被盘中 30 秒自动刷新写入多个同一天不同秒级时间戳
    dup_daily = [
        {"time": 1795493716, "open": 3636.4, "high": 3676.7, "low": 3618.5, "close": 3631.2, "volume": 100},
        {"time": 1795494022, "open": 3636.4, "high": 3676.7, "low": 3618.5, "close": 3629.0, "volume": 120},
        {"time": 1795496400, "open": 3636.4, "high": 3676.7, "low": 3545.4, "close": 3561.9, "volume": 200},
    ]
    cnt = market.save_candles(conn, "GOLD", "1d", dup_daily)
    assert cnt == 1
    out = market.get_candles(conn, "GOLD", "1d", allow_network=False)
    assert out["barCount"] == 1
    assert out["lastPrice"] == 3561.9

    # 模拟 15m 盘中实时末根 12:45 + 12:52 合并为同一根 12:45 蜡烛
    dup_15m = [
        {"time": 1795524300, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 500},
        {"time": 1795524720, "open": 100.5, "high": 102.0, "low": 99.8, "close": 101.8, "volume": 750},
    ]
    cnt15 = market.save_candles(conn, "NVDA", "15m", dup_15m)
    assert cnt15 == 1
    out15 = market.get_candles(conn, "NVDA", "15m", allow_network=False)
    assert out15["candles"][0]["high"] == 102.0
    assert out15["candles"][0]["low"] == 99.5
    assert out15["candles"][0]["close"] == 101.8


def test_concurrent_sqlite_writes_are_thread_safe(tmp_path: Path, monkeypatch) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from trade_journal import db

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_conc"))
    conn = db.connect(tmp_path / "tj_conc" / "journal.db")
    db.init_db(conn)

    def writer_and_reader(idx: int) -> int:
        bars = [
            {"time": 1795000000 + d * 86400, "open": 100.0 + idx, "high": 105.0, "low": 98.0, "close": 102.0, "volume": 1000}
            for d in range(20)
        ]
        sym = f"SYM{idx % 6}"
        iv = "1d" if idx % 2 == 0 else "1wk"
        cnt = market.save_candles(conn, sym, iv, bars)
        got = market.get_candles(conn, sym, iv, allow_network=False)
        assert got["barCount"] == cnt
        assert all(isinstance(c["time"], int) for c in got["candles"])
        return cnt

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(writer_and_reader, range(32)))
    assert all(r == 20 if idx % 2 == 0 else r >= 3 for idx, r in enumerate(results))


def test_ai_generation_config_and_thought_filtering() -> None:
    from trade_journal import ai

    # Gemini 3+ / 4 uses thinkingLevel (never thinkingBudget)
    fast_38 = ai.build_generation_config("gemini-3.8-flash", tier="fast", response_mime_type="application/json")
    assert fast_38 == {
        "responseMimeType": "application/json",
        "thinkingConfig": {"thinkingLevel": "LOW"},
    }

    pro_4 = ai.build_generation_config("gemini-4-neon", tier="pro", pro_thinking="high")
    assert pro_4 == {"thinkingConfig": {"thinkingLevel": "HIGH"}}

    pro_4_xhigh = ai.build_generation_config("gemini-4-carbon", tier="pro", pro_thinking="xhigh")
    assert pro_4_xhigh == {"thinkingConfig": {"thinkingLevel": "XHIGH"}}

    # Legacy Gemini 2.5 uses thinkingBudget (0 for fast, dynamic/budget for pro)
    fast_25 = ai.build_generation_config("gemini-2.5-flash", tier="fast", response_mime_type="application/json")
    assert fast_25 == {
        "responseMimeType": "application/json",
        "thinkingConfig": {"thinkingBudget": 0},
    }
    pro_25_dyn = ai.build_generation_config("gemini-2.5-pro", tier="pro", pro_thinking="high")
    assert pro_25_dyn == {"thinkingConfig": {"thinkingBudget": -1}}
    pro_25_num = ai.build_generation_config("gemini-2.5-pro", tier="pro", pro_thinking="8192")
    assert pro_25_num == {"thinkingConfig": {"thinkingBudget": 8192}}

    # Thought parts must be filtered out so chain-of-thought never leaks into output
    payload = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "内部推理草稿不应输出"},
                        {"text": '{"title": "精准复盘"}'},
                    ]
                }
            }
        ]
    }
    assert ai.extract_text(payload) == '{"title": "精准复盘"}'


def test_ai_tiered_model_routing_across_three_endpoints(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import ai, db

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_ai"))
    monkeypatch.setenv("GOOGLE_API_KEY", "test-key-123")
    monkeypatch.setenv("GEMINI_FAST_MODEL", "models/gemini-3.8-flash")
    monkeypatch.setenv("GEMINI_PRO_MODEL", "gemini-4-neon")
    monkeypatch.setenv("GEMINI_PRO_THINKING", "high")

    db_file = tmp_path / "tj_ai" / "journal.db"
    conn = db.connect(db_file)
    db.init_db(conn)
    # 写入少量本地 K 线缓存避免 coach_reply 触发网络请求
    bars = [
        {"time": 1760000000 + d * 86400, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000}
        for d in range(10)
    ]
    market.save_candles(conn, "NVDA", "1d", bars)
    market.save_candles(conn, "VIX", "1d", bars)

    captured_calls: list[dict] = []

    class _FakeResp:
        def __init__(self, payload: dict) -> None:
            self.status_code = 200
            self.text = ""
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    def fake_post(url: str, *, params=None, headers=None, json=None, timeout=None):
        captured_calls.append({"url": url, "json": json, "timeout": timeout})
        if "gemini-3.8-flash" in url:
            body_text = (
                '{"title": "NVDA 突破踏空复盘", "outcome": "missed", "primary_symbol": "NVDA", '
                '"symbols": ["NVDA"], "bias_tags": ["踏空犹豫"], "context_note": "放量突破", '
                '"execution_note": "没上车", "did_right_note": "没乱追", '
                '"should_have_note": "0.5R 试仓 Call", "takeaway_note": "锁死最大亏损直接上车", "needs_chart": "single"}'
            )
        else:
            body_text = "1. 核心漏洞：高赔率窗口不敢下注。\n2. 拍板 3 问：① NVDA ② 3DTE Call ③ 最大亏 $500。"
        return _FakeResp(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "内部思考过程"},
                                {"text": body_text},
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(ai.httpx, "post", fake_post)
    monkeypatch.setattr(
        app_mod.morning,
        "build_morning_summary",
        lambda conn, force=False, allow_network=True: {
            "regime": "extreme",
            "regimeLabel": "极端大波动",
            "freshness": {"label": "本地缓存"},
            "vix": {"price": 28.5, "percentile60d": 92.0, "percentile1y": 88.0, "dayPct": 12.0, "weekPct": 25.0, "squeezeRatio": 1.4, "stateLabel": "恐慌放大"},
            "thermometer": {"totalCount": 1, "latestDate": "2026-11-27", "medianPct": -4.2, "meanPct": -4.2, "upCount": 0, "downCount": 1, "rarityHeadline": "1年罕见", "groupStats": []},
            "plan": {"step1_note": "大盘承压", "step2_note": "SMH 弱", "step3_note": "等止跌"},
        },
    )

    client = TestClient(app_mod.create_app(db_file))

    # 0. Bootstrap exposes active fast/pro models
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert boot.json()["aiModels"] == {
        "provider": "api",
        "fast": "gemini-3.8-flash",
        "pro": "gemini-4-neon",
        "proThinking": "high",
    }

    # 1. Organize uses FAST model + low thinking + JSON mime type
    ce = client.post("/api/entries", json={"symbol": "NVDA", "raw_note": "今天 NVDA 放量突破没敢买 Call"})
    eid = ce.json()["entry"]["id"]
    org = client.post(f"/api/entries/{eid}/organize", json={})
    assert org.status_code == 200
    assert org.json()["model"] == "gemini-3.8-flash"
    assert org.json()["entry"]["title"] == "NVDA 突破踏空复盘"
    assert "gemini-3.8-flash:generateContent" in captured_calls[0]["url"]
    assert captured_calls[0]["json"]["generationConfig"] == {
        "responseMimeType": "application/json",
        "thinkingConfig": {"thinkingLevel": "LOW"},
    }
    assert captured_calls[0]["timeout"] == ai.FAST_TIMEOUT_SEC

    # 2. Volatility Coach uses PRO model + HIGH thinking + longer timeout
    coach = client.post("/api/coach/reply", json={"message": "VIX 飙到 28 了，我在犹豫要不要抄底 NVDA"})
    assert coach.status_code == 200
    assert coach.json()["model"] == "gemini-4-neon"
    assert "内部思考过程" not in coach.json()["reply"]
    assert "gemini-4-neon:generateContent" in captured_calls[1]["url"]
    assert captured_calls[1]["json"]["generationConfig"] == {
        "thinkingConfig": {"thinkingLevel": "HIGH"},
    }
    assert captured_calls[1]["timeout"] == ai.PRO_TIMEOUT_SEC

    # 3. Behavior Mode Review uses PRO model + HIGH thinking + longer timeout
    rev = client.post("/api/ai/review", json={"focus": "踏空问题"})
    assert rev.status_code == 200
    assert rev.json()["model"] == "gemini-4-neon"
    assert "内部思考过程" not in rev.json()["reply"]
    assert "gemini-4-neon:generateContent" in captured_calls[2]["url"]
    assert captured_calls[2]["json"]["generationConfig"] == {
        "thinkingConfig": {"thinkingLevel": "HIGH"},
    }
    assert captured_calls[2]["timeout"] == ai.PRO_TIMEOUT_SEC


def test_ai_provider_auto_resolution_and_agy_cli_headless(monkeypatch) -> None:
    import subprocess
    from trade_journal import ai

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_PROVIDER", "auto")
    monkeypatch.setattr(ai, "find_agy_bin", lambda: "/fake/bin/agy")
    monkeypatch.setattr(ai, "find_gemini_cli_bin", lambda: "/fake/bin/gemini")
    assert ai.resolve_provider() == "agy"

    seen_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(cmd)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout='{"status":"SUCCESS","response":"推演完成：锁死 0.5R 上限。"}',
            stderr="",
        )

    monkeypatch.setattr(ai.subprocess, "run", fake_run)
    text_fast, m_fast = ai.generate_content("整理口述", tier="fast")
    assert text_fast == "推演完成：锁死 0.5R 上限。"
    assert m_fast == f"agy:{ai.DEFAULT_AGY_FAST_MODEL}"
    assert "--model" in seen_cmds[0] and seen_cmds[0][seen_cmds[0].index("--model") + 1] == ai.DEFAULT_AGY_FAST_MODEL
    assert "--disable-slash-commands" in seen_cmds[0]

    monkeypatch.setenv("AGY_PRO_MODEL", "gemini-4-carbon-high")
    text_pro, m_pro = ai.generate_content("深度复盘", tier="pro")
    assert text_pro == "推演完成：锁死 0.5R 上限。"
    assert m_pro == "agy:gemini-4-carbon-high"
    assert "--model" in seen_cmds[1] and seen_cmds[1][seen_cmds[1].index("--model") + 1] == "gemini-4-carbon-high"


def test_ai_gemini_cli_headless_and_error_hint(monkeypatch) -> None:
    import subprocess
    from trade_journal import ai

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_PROVIDER", "auto")
    monkeypatch.setattr(ai, "find_agy_bin", lambda: None)
    monkeypatch.setattr(ai, "find_gemini_cli_bin", lambda: "/fake/bin/gemini")
    assert ai.resolve_provider() == "gemini-cli"

    def fake_run_ok(cmd, **kwargs):
        assert "--skip-trust" in cmd
        assert "-o" in cmd and cmd[cmd.index("-o") + 1] == "json"
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout='{"response":"行为漏洞：高频踏空后追高。"}',
            stderr="Loaded cached credentials.\n",
        )

    monkeypatch.setattr(ai.subprocess, "run", fake_run_ok)
    txt, model = ai.generate_content("审计复盘", tier="pro")
    assert txt == "行为漏洞：高频踏空后追高。"
    assert model == f"gemini-cli:{ai.DEFAULT_GEMINI_CLI_PRO_MODEL}"

    # Verify helpful error message when personal OAuth is rejected by Gemini CLI
    def fake_run_err(cmd, **kwargs):
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=1,
            stdout="",
            stderr="An unexpected critical error occurred: This client is no longer supported for Gemini Code Assist for individuals.",
        )

    monkeypatch.setattr(ai.subprocess, "run", fake_run_err)
    try:
        ai.generate_content("审计复盘", tier="pro")
        assert False, "expected GeminiError"
    except ai.GeminiError as exc:
        assert exc.status_code == 502
        assert "Antigravity CLI" in str(exc)


def test_market_catalyst_calendar_and_big_move_outlook(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, events

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_ev"))
    db_file = tmp_path / "tj_ev" / "journal.db"
    conn = db.connect(db_file)
    db.init_db(conn)

    # 1. 验证黑五半天盘 + 高 VIX 组合输出高概率大波动预警与未来重磅催化（FOMC / AVGO / MU / NVDA）
    outlook = events.build_catalyst_outlook(
        conn,
        today_str="2026-11-27",
        vix={"price": 26.8, "percentile60d": 93.3, "percentile1y": 95.6, "squeezeRatio": 1.56, "state": "expansion"},
        thermometer={"totalCount": 34, "medianPct": -1.01, "severity": "normal", "extremeDaysInYear": 74, "tradingDaysInYear": 252},
    )
    assert outlook["session"]["kind"] == "half_day"
    assert "黑五" in outlook["session"]["label"]
    assert outlook["bigMove"]["level"] == "extreme"
    assert outlook["bigMove"]["score"] >= 70
    up_titles = [e["title"] for e in outlook["upcomingEvents"]]
    assert any("FOMC" in t for t in up_titles)
    assert any("NVDA" in t for t in up_titles)
    assert any("MU" in t for t in up_titles)

    # 2. 验证 /api/events CRUD 与 /api/calendar 月历事件合并（含自动计算的四巫日）
    client = TestClient(app_mod.create_app(db_file))
    cal_dec = client.get("/api/calendar?month=2026-12")
    assert cal_dec.status_code == 200
    days_dec = cal_dec.json()["days"]
    assert "2026-12-09" in days_dec
    dec9_titles = [e["title"] for e in days_dec["2026-12-09"]["events"]]
    assert any("FOMC" in t for t in dec9_titles) and any("AVGO" in t for t in dec9_titles)
    assert "2026-12-18" in days_dec
    assert any("四巫日" in e["title"] for e in days_dec["2026-12-18"]["events"])

    # 添加与删除自定义催化事件
    created = client.post(
        "/api/events",
        json={
            "event_date": "2026-12-03",
            "title": "关税听证会窗口",
            "category": "custom",
            "impact": "high",
            "symbol": "SMH",
            "time_label": "盘中",
            "note": "关注半导体供应链表态",
        },
    )
    assert created.status_code == 200
    ev_id = created.json()["event"]["db_id"]

    pkg = client.get("/api/packages/2026-12-03")
    assert pkg.status_code == 200
    assert any(e["title"] == "关税听证会窗口" for e in pkg.json()["events"])

    deleted = client.delete(f"/api/events/{ev_id}")
    assert deleted.status_code == 200
    pkg2 = client.get("/api/packages/2026-12-03")
    assert all(e["title"] != "关税听证会窗口" for e in pkg2.json()["events"])


def test_clean_extended_spikes_and_rth_filter(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from trade_journal import db

    et = ZoneInfo("America/New_York")

    def ts(m: int, d: int, h: int, mn: int = 0) -> int:
        return int(datetime(2026, m, d, h, mn, tzinfo=et).timestamp())

    # 模拟 VST 真实遇到过的两种盘外假毛刺 + 一次真实盘后财报跳空
    raw_bars = [
        {"time": ts(11, 25, 15, 30), "open": 120.98, "high": 121.60, "low": 120.73, "close": 121.32, "volume": 729464},
        # 假跳空棒：V=0 瞬间飙到 130.05，下一根立刻回到 121.30 → 应被剔除
        {"time": ts(11, 25, 16, 0), "open": 121.32, "high": 130.05, "low": 121.08, "close": 130.05, "volume": 0},
        {"time": ts(11, 25, 17, 0), "open": 121.30, "high": 121.70, "low": 120.62, "close": 121.62, "volume": 0},
        # 假插针影线：V=0 实体 122.56->122.20，高点插针 128.50 → 高点应被钳位回 122.56
        {"time": ts(11, 27, 13, 0), "open": 122.43, "high": 122.89, "low": 122.17, "close": 122.62, "volume": 0},
        {"time": ts(11, 27, 14, 0), "open": 122.56, "high": 128.50, "low": 122.20, "close": 122.20, "volume": 0},
        {"time": ts(11, 27, 15, 0), "open": 122.89, "high": 122.94, "low": 122.89, "close": 122.94, "volume": 0},
        # 真实财报跳空：跳涨 +8% 且下一根稳稳站在高位 → 必须完整保留
        {"time": ts(11, 27, 16, 0), "open": 132.50, "high": 133.20, "low": 131.80, "close": 132.90, "volume": 0},
        {"time": ts(11, 27, 17, 0), "open": 132.80, "high": 133.50, "low": 132.20, "close": 133.10, "volume": 0},
    ]
    cleaned = market._clean_extended_spikes(raw_bars, is_us_equity=True)
    assert len(cleaned) == 7  # 130.05 假棒被剔除
    assert all(b["high"] < 125.0 for b in cleaned if b["time"] < ts(11, 27, 16, 0))  # 128.50 假插针被收回
    assert any(b["close"] == 132.90 for b in cleaned)  # 真实 +8% 财报跳空被完整保留

    # 验证 4h 按美东 04/08/12/16 ET 对齐且 extended=False (RTH) 可过滤盘前盘后
    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_rth"))
    conn = db.connect(tmp_path / "tj_rth" / "journal.db")
    db.init_db(conn)
    eq_15m = [
        {"time": ts(11, 30, 4, 0), "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5, "volume": 0},
        {"time": ts(11, 30, 9, 30), "open": 101.0, "high": 102.0, "low": 100.8, "close": 101.5, "volume": 50000},
        {"time": ts(11, 30, 10, 0), "open": 101.5, "high": 102.5, "low": 101.2, "close": 102.2, "volume": 60000},
        {"time": ts(11, 30, 17, 0), "open": 102.2, "high": 102.4, "low": 102.0, "close": 102.1, "volume": 0},
    ]
    market.save_candles(conn, "VST", "15m", eq_15m)
    ext_res = market.get_candles(conn, "VST", "15m", allow_network=False, extended=True)
    rth_res = market.get_candles(conn, "VST", "15m", allow_network=False, extended=False)
    assert ext_res["barCount"] == 4
    assert rth_res["barCount"] == 2


def test_public_readonly_spectator_and_admin_password_login(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_auth"))
    monkeypatch.setenv("TRADE_JOURNAL_ADMIN_PASSWORD", "super-secret-park-pass")
    monkeypatch.setenv("TRADE_JOURNAL_SECURE_COOKIES", "0")

    client = TestClient(app_mod.create_app(tmp_path / "tj_auth" / "journal.db"))

    # 1. 健康检查与公开只读接口正常开放
    assert client.get("/healthz").json() == {"ok": True}
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert boot.json()["authEnabled"] is True
    assert boot.json()["isAdmin"] is False
    assert boot.json()["canEdit"] is False
    assert client.get("/api/calendar?month=2026-12").status_code == 200
    assert client.get("/api/events?month=2026-12").status_code == 200

    # 2. 访客禁止写入、删除、改计划、加事件或消耗 AI
    assert client.post("/api/entries", json={"symbol": "NVDA", "title": "访客非法写入"}).status_code == 401
    assert client.post("/api/plans/today", json={"step1_note": "非法修改"}).status_code == 401
    assert client.post("/api/rules", json={"rule_text": "非法铁律"}).status_code == 401
    assert client.post("/api/events", json={"event_date": "2026-12-05", "title": "非法事件"}).status_code == 401
    assert client.post("/api/ai/review", json={}).status_code == 401
    assert client.post("/api/coach/reply", json={"message": "hello"}).status_code == 401

    # 3. 错误密码被拒
    bad = client.post("/api/auth/login", json={"password": "wrong"})
    assert bad.status_code == 401

    # 4. 正确密码登录后获得 HttpOnly Cookie，解锁全部写入能力
    ok = client.post("/api/auth/login", json={"password": "super-secret-park-pass"})
    assert ok.status_code == 200
    assert ok.json()["isAdmin"] is True and ok.json()["canEdit"] is True

    me = client.get("/api/auth/me").json()
    assert me["isAdmin"] is True and me["canEdit"] is True

    ce = client.post("/api/entries", json={"symbol": "GOLD", "title": "管理员正式复盘"})
    assert ce.status_code == 200
    assert ce.json()["entry"]["title"] == "管理员正式复盘"

    # 5. 退出登录后重新回到只读围观态
    lo = client.post("/api/auth/logout")
    assert lo.status_code == 200
    assert lo.json()["canEdit"] is False
    assert client.post("/api/entries", json={"symbol": "NVDA", "title": "退出后写入"}).status_code == 401


def test_mtf_pattern_detector_and_endpoint(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, market, mtf
    from trade_journal.app import create_app

    # 1. 构造标准 W 底（双底）：102 -> 96.0 -> 101.2 -> 96.2 -> 101.8（放量突破颈线，无 M 顶假峰）
    prices = [
        102.0, 101.0, 100.0, 99.0, 98.0, 97.0, 96.0,
        96.8, 97.9, 99.0, 100.2, 101.2,
        100.4, 99.2, 98.0, 97.1, 96.2,
        97.0, 98.1, 99.3, 100.2, 100.9, 101.5, 102.0, 102.4,
    ]
    w_bars = [
        {"time": 1700000000 + i * 900, "open": p, "high": p + 0.35, "low": p - 0.35, "close": p, "volume": 1000}
        for i, p in enumerate(prices)
    ]
    pat = mtf.detect_classic_pattern(w_bars)
    assert pat is not None
    assert pat["type"] == "double_bottom"
    assert pat["bias"] == "bullish"
    assert pat["neckline"] is not None

    # 2. 平坦横盘噪声不应强行造出形态
    flat_bars = [
        {"time": 1700000000 + i * 900, "open": 100.0, "high": 100.1, "low": 99.9, "close": 100.0, "volume": 100}
        for i in range(40)
    ]
    assert mtf.detect_classic_pattern(flat_bars) is None

    # 3. 端到端测试 /api/analysis/mtf（纯本地缓存，无需联网）
    from trade_journal.app import create_app
    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path))
    monkeypatch.setenv("TRADE_JOURNAL_CACHE_ONLY", "1")
    app = create_app(db_path=tmp_path / "journal.db")
    conn = db.connect(tmp_path / "journal.db")
    db.init_db(conn)
    for iv, step in (("1wk", 604800), ("4h", 14400), ("15m", 900), ("5m", 300)):
        bars = [
            {
                "time": 1700000000 + i * step,
                "open": 3600 + (i % 15) * 3.0,
                "high": 3610 + (i % 15) * 3.5,
                "low": 3592 + (i % 15) * 2.5,
                "close": 3604 + (i % 15) * 3.0,
                "volume": 5000,
            }
            for i in range(60)
        ]
        market.save_candles(conn, "GOLD", iv, bars, yahoo_sym="GC=F", exchange="CMX")
    conn.close()

    client = TestClient(app)
    r = client.get("/api/analysis/mtf?symbol=GOLD&extended=false&side=long")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert set(body["frames"].keys()) == {"1wk", "4h", "15m", "5m"}
    assert body["frames"]["1wk"]["analysis"]["rangeHigh"] is not None
    assert body["frames"]["4h"]["analysis"]["rangeLow"] is not None
    plan = body["plan"]
    assert plan is not None and plan["side"] == "long"
    assert plan["sl"] < plan["entry"] < plan["tp1"] < plan["tp2"]
    assert plan["entryReason"] and plan["slReason"] and plan["tpReason"]


def test_wick_rejection_doji_filter_slope_fade_and_signals_api(tmp_path: Path, monkeypatch) -> None:
    from trade_journal import db, market, signals
    from trade_journal.app import create_app

    # 1. 构造 4H 箱体（3450–3700），末尾出现一根对称十字星（应被过滤）+ 一根标准长上影回收（应命中）
    bars = []
    for i in range(30):
        px = 3460 + (i % 10) * 24.0
        bars.append({"time": 1700000000 + i * 14400, "open": px - 5, "high": px + 10, "low": px - 12, "close": px + 4, "volume": 1000})
    # 对称十字星（上下影等长，无方向意义）
    bars.append({"time": 1700000000 + 30 * 14400, "open": 3680.0, "high": 3715.0, "low": 3645.0, "close": 3682.0, "volume": 1000})
    wicks_doji = signals.detect_wick_rejections(bars, window_bars=40, recent_scan=1)
    assert wicks_doji == []

    # 非对称长上影线回收（上影 48 点，实体 4 点，下影 4 点，收盘回落箱体内）
    bars.append({"time": 1700000000 + 31 * 14400, "open": 3668.0, "high": 3716.0, "low": 3660.0, "close": 3664.0, "volume": 1000})
    wicks_hit = signals.detect_wick_rejections(bars, window_bars=40, recent_scan=1)
    assert len(wicks_hit) == 1
    assert wicks_hit[0]["kind"] == "upper_wick_reject"
    assert wicks_hit[0]["bias"] == "short"

    # 后续 K 线强势突破上影高点（3716 -> 3780），旧上影看空信号必须立即失效
    bars_broken = bars + [{"time": 1700000000 + 32 * 14400, "open": 3680.0, "high": 3790.0, "low": 3678.0, "close": 3780.0, "volume": 1500}]
    assert signals.detect_wick_rejections(bars_broken, window_bars=40, recent_scan=4) == []

    # 尚未收盘的实时 4H K 线绝不触发确认长影线信号；收盘后才确认触发
    last_bar_ts = bars[-1]["time"]
    assert signals.detect_wick_rejections(
        bars, window_bars=40, recent_scan=1, bar_seconds=14400, now_ts=last_bar_ts + 7200
    ) == []
    assert len(signals.detect_wick_rejections(
        bars, window_bars=40, recent_scan=1, bar_seconds=14400, now_ts=last_bar_ts + 14400
    )) == 1

    # 1.5 验证关键位大尺寸吞没（>= 0.9x ATR）：小振幅碎片吞没与中轴吞没被拒绝；箱体上沿大尺寸看跌吞没被识别；破高失效
    small_engulf = bars[:-2] + [
        {"time": 1700000000 + 30 * 14400, "open": 3680.0, "high": 3684.0, "low": 3679.0, "close": 3683.0, "volume": 400},
        {"time": 1700000000 + 31 * 14400, "open": 3684.0, "high": 3685.0, "low": 3677.0, "close": 3678.0, "volume": 400},
    ]
    assert signals.detect_engulfing_reversals(small_engulf, window_bars=40, recent_scan=2) == []

    big_engulf_bars = bars[:-2] + [
        {"time": 1700000000 + 30 * 14400, "open": 3676.0, "high": 3706.0, "low": 3674.0, "close": 3702.0, "volume": 1200},
        {"time": 1700000000 + 31 * 14400, "open": 3703.0, "high": 3714.0, "low": 3662.0, "close": 3666.0, "volume": 1800},
    ]
    eng_hits = signals.detect_engulfing_reversals(big_engulf_bars, window_bars=40, recent_scan=2)
    assert len(eng_hits) == 1
    assert eng_hits[0]["kind"] == "bearish_engulfing"
    assert eng_hits[0]["bias"] == "short"
    # 破极值高点立刻失效
    assert signals.detect_engulfing_reversals(
        big_engulf_bars + [{"time": 1700000000 + 32 * 14400, "open": 3670.0, "high": 3730.0, "low": 3668.0, "close": 3726.0, "volume": 1500}],
        window_bars=40,
        recent_scan=4,
    ) == []

    # 2. 测试 /api/signals/radar 端点（仅扫 4H + 15M，不扫 5M 噪音；15M 大尺寸吞没与 4H 同向共振）
    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path))
    monkeypatch.setenv("TRADE_JOURNAL_CACHE_ONLY", "1")
    app = create_app(db_path=tmp_path / "journal.db")
    conn = db.connect(tmp_path / "journal.db")
    db.init_db(conn)
    market.save_candles(conn, "GOLD", "4h", bars, yahoo_sym="GC=F", exchange="CMX")
    # 写入 15m 关键位大尺寸看跌吞没（应命中 sniper）+ 5m 长上影（不应出现在雷达中）
    bars_15m = []
    for i in range(30):
        px = 3600 + (i % 10) * 10.0
        bars_15m.append({"time": 1700000000 + i * 900, "open": px - 3, "high": px + 5, "low": px - 5, "close": px + 2, "volume": 500})
    bars_15m.append({"time": 1700000000 + 30 * 900, "open": 3680.0, "high": 3704.0, "low": 3678.0, "close": 3700.0, "volume": 800})
    bars_15m.append({"time": 1700000000 + 31 * 900, "open": 3701.0, "high": 3710.0, "low": 3668.0, "close": 3672.0, "volume": 1200})
    market.save_candles(conn, "GOLD", "15m", bars_15m, yahoo_sym="GC=F", exchange="CMX")
    bars_5m = [
        {"time": 1700000000 + i * 300, "open": 3600 + (i % 10) * 10.0 - 2, "high": 3600 + (i % 10) * 10.0 + 4, "low": 3600 + (i % 10) * 10.0 - 4, "close": 3600 + (i % 10) * 10.0 + 1, "volume": 500}
        for i in range(30)
    ] + [{"time": 1700000000 + 30 * 300, "open": 3682.0, "high": 3712.0, "low": 3678.0, "close": 3680.0, "volume": 600}]
    market.save_candles(conn, "GOLD", "5m", bars_5m, yahoo_sym="GC=F", exchange="CMX")
    conn.close()

    client = TestClient(app)
    r = client.get("/api/signals/radar?extended=false")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert any(a["symbol"] == "GOLD" and a["level"] == "4h" and a["bias"] == "short" for a in body["alerts"])
    assert any(a["symbol"] == "GOLD" and a["level"] == "15m" and a["bias"] == "short" and a["priority"] == "sniper" for a in body["alerts"])
    assert not any(a["level"] == "5m" for a in body["alerts"])
    gold_row = next(row for row in body["matrix"] if row["symbol"] == "GOLD")
    assert any("吞没" in item["badge"] and item.get("aligned") is True for item in gold_row["col15m"])

    # 验证动态自选池规则：有 4H 信号的非核心股（NVDA）出现，无 4H 信号的非核心股（AAPL）隐藏
    conn2 = db.connect(tmp_path / "journal.db")
    market.save_candles(conn2, "NVDA", "4h", bars, yahoo_sym="NVDA", exchange="NMS")
    market.save_candles(conn2, "NVDA", "15m", bars_15m, yahoo_sym="NVDA", exchange="NMS")
    market.save_candles(conn2, "AAPL", "4h", bars[:-2], yahoo_sym="AAPL", exchange="NMS")
    conn2.close()
    r2 = client.get("/api/signals/radar?extended=true")
    assert r2.status_code == 200
    m2 = r2.json()["matrix"]
    syms_in_matrix = [row["symbol"] for row in m2]
    assert "NVDA" in syms_in_matrix
    assert "AAPL" not in syms_in_matrix
    nvda_row = next(row for row in m2 if row["symbol"] == "NVDA")
    assert nvda_row["pinned"] is False and nvda_row["hasSniper"] is True


def test_daily_review_hypothetical_pnl_csv_and_weekly_api(tmp_path: Path, monkeypatch) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from trade_journal import db, market, review
    from trade_journal.app import create_app

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path))
    monkeypatch.setenv("TRADE_JOURNAL_CACHE_ONLY", "1")
    app = create_app(db_path=tmp_path / "journal.db")
    conn = db.connect(tmp_path / "journal.db")
    db.init_db(conn)

    tz = ZoneInfo("Asia/Shanghai")
    base_ts = int(datetime(2026, 12, 4, 0, 0, tzinfo=tz).timestamp())
    # 构造前段 45 根 + 当日大尺寸看跌吞没 + 后续下跌止盈的 15m 序列
    bars_15m = []
    for i in range(-45, 0):
        px = 3650 + (i % 8) * 6.0
        bars_15m.append({"time": base_ts + i * 900, "open": px - 2, "high": px + 4, "low": px - 4, "close": px + 1, "volume": 500})
    # 当日 00:00 冲高 + 00:15 大阴线吞没
    bars_15m.append({"time": base_ts, "open": 3692.0, "high": 3708.0, "low": 3690.0, "close": 3706.0, "volume": 900})
    bars_15m.append({"time": base_ts + 900, "open": 3707.0, "high": 3712.0, "low": 3682.0, "close": 3685.0, "volume": 1400})
    # 后续大跌触发 2R 止盈
    for k in range(2, 10):
        px = 3682.0 - k * 14.0
        bars_15m.append({"time": base_ts + k * 900, "open": px + 4, "high": px + 6, "low": px - 6, "close": px - 2, "volume": 800})
    market.save_candles(conn, "GOLD", "15m", bars_15m, yahoo_sym="GC=F", exchange="CMX")
    conn.close()

    client = TestClient(app)
    r = client.get("/api/reviews/2026-12-04?regenerate=true")
    assert r.status_code == 200
    item = r.json()["item"]
    assert item["review_date"] == "2026-12-04"
    assert len(item["signals"]) >= 1
    sig = item["signals"][0]
    assert sig["symbol"] == "GOLD"
    assert sig["outcome"] == "win" and sig["pnl_r"] >= 1.5

    # 测试人工标注「会进」与统计实时重算
    rp = client.patch(f"/api/reviews/signals/{sig['id']}", json={"user_verdict": "take", "user_note": "形态很干净"})
    assert rp.status_code == 200
    assert rp.json()["signal"]["user_verdict"] == "take"
    assert rp.json()["stats"]["humanTake"]["total"] == 1

    # 测试 Excel UTF-8 BOM CSV 导出
    rcsv = client.get("/api/reviews/export-csv?review_date=2026-12-04")
    assert rcsv.status_code == 200
    assert rcsv.content.startswith(b"\xef\xbb\xbf")
    assert "Hypothetical P&L (R)".encode("utf-8") in rcsv.content

    # 测试每周汇总端点
    rwk = client.get("/api/reviews/weekly")
    assert rwk.status_code == 200
    assert rwk.json()["week"] == "2026-W49"
    assert rwk.json()["stats"]["overall"]["total"] >= 1

    # 验证单标的持仓互斥逻辑：前 1 笔未平仓前来的新信号标记为 ignored 且不计入 overall / netR
    sample_rows = [
        {"symbol": "GOLD", "signal_cat": "15M长影线", "outcome": "win", "pnl_r": 2.0, "pnl_pct": 1.0, "aligned_4h": 1, "exec_status": "executed"},
        {"symbol": "GOLD", "signal_cat": "15M吞没", "outcome": "win", "pnl_r": 2.0, "pnl_pct": 1.0, "aligned_4h": 1, "exec_status": "ignored_same"},
    ]
    st = review.compute_ledger_stats(sample_rows)
    assert st["overall"]["total"] == 1
    assert st["overall"]["netR"] == 2.0
    assert st["ignoredCount"] == 1


def test_weekday_guard_dual_briefing_manual_review_and_calendar_pnl(tmp_path: Path, monkeypatch) -> None:
    """验证：1) 周末不自动落库生成早报/复盘；2) 早报双版本互不覆盖；3) 复盘手动评论+实盘PnL保留；4) 日历显示计划+复盘+系统/实盘PnL。"""
    from datetime import datetime
    from trade_journal import db, market

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_dual"))
    monkeypatch.delenv("TRADE_JOURNAL_ADMIN_PASSWORD", raising=False)
    db_file = tmp_path / "tj_dual" / "journal.db"

    # 1. 周末回退到周五
    assert db.is_weekend_date("2026-12-05") is True  # Saturday
    assert db.is_weekend_date("2026-12-06") is True  # Sunday
    assert db.is_weekend_date("2026-12-04") is False  # Friday
    assert db.latest_trading_date_str(datetime(2026, 12, 5, 14, 0, tzinfo=db.CN)) == "2026-12-04"
    assert db.latest_trading_date_str(datetime(2026, 12, 6, 18, 0, tzinfo=db.CN)) == "2026-12-04"
    assert db.latest_trading_date_str(datetime(2026, 12, 7, 9, 0, tzinfo=db.CN)) == "2026-12-07"

    app = app_mod.create_app(db_file)
    client = TestClient(app)

    # 2. 请求周六日期不写库，返回周末休市提示
    sat_bf = client.get("/api/briefings/2026-12-05")
    assert sat_bf.status_code == 200
    assert sat_bf.json()["item"]["is_weekend"] is True
    assert all(x["brief_date"] != "2026-12-05" for x in sat_bf.json()["items"])

    sat_rv = client.get("/api/reviews/2026-12-05")
    assert sat_rv.status_code == 200
    assert sat_rv.json()["item"]["is_weekend"] is True
    assert all(x["review_date"] != "2026-12-05" for x in sat_rv.json()["items"])

    # 3. 周五早报双版本：先生成机器原版，再保存人工调整版，再重生成机器原版不能覆盖人工调整版
    fri_bf = client.get("/api/briefings/2026-12-04")
    assert fri_bf.status_code == 200
    machine_orig = fri_bf.json()["item"]["machine_markdown"]
    assert machine_orig

    save_h = client.put(
        "/api/briefings/2026-12-04/human",
        json={"title": "人工调整 · 12-04 非农空仓", "markdown": "# 人工计划\n- 非农夜保持空仓，BTC/ETH 不做多"},
    )
    assert save_h.status_code == 200
    h_item = save_h.json()["item"]
    assert h_item["has_human_version"] is True
    assert h_item["machine_markdown"] == machine_orig
    assert "非农夜保持空仓" in h_item["human_markdown"]

    regen_bf = client.get("/api/briefings/2026-12-04?regenerate=true")
    assert regen_bf.status_code == 200
    assert regen_bf.json()["item"]["has_human_version"] is True
    assert "非农夜保持空仓" in regen_bf.json()["item"]["human_markdown"]

    # 4. 周五复盘 + 手动复盘评论与实盘 PnL，重生成自动复盘后仍保留手动复盘
    conn = db.connect(db_file)
    base_ts = int(datetime(2026, 12, 4, 10, 0, tzinfo=db.CN).timestamp())
    bars_15m = []
    for k in range(50):
        t = base_ts - (50 - k) * 900
        px = 3600.0 + k * 2.0
        bars_15m.append({"time": t, "open": px - 2, "high": px + 3, "low": px - 4, "close": px, "volume": 500})
    bars_15m.append({"time": base_ts, "open": 3700.0, "high": 3710.0, "low": 3696.0, "close": 3706.0, "volume": 900})
    bars_15m.append({"time": base_ts + 900, "open": 3707.0, "high": 3712.0, "low": 3682.0, "close": 3685.0, "volume": 1400})
    for k in range(2, 10):
        px = 3682.0 - k * 14.0
        bars_15m.append({"time": base_ts + k * 900, "open": px + 4, "high": px + 6, "low": px - 6, "close": px - 2, "volume": 800})
    market.save_candles(conn, "GOLD", "15m", bars_15m, yahoo_sym="GC=F", exchange="CMX")
    conn.close()

    rv_auto = client.get("/api/reviews/2026-12-04?regenerate=true")
    assert rv_auto.status_code == 200

    rv_man = client.put(
        "/api/reviews/2026-12-04/manual",
        json={"manual_review": "非农夜严格空仓，100% 遵守纪律，规避了假突破。", "actual_pnl": "$0 (空仓)", "actual_trades": 0},
    )
    assert rv_man.status_code == 200
    assert rv_man.json()["item"]["actual_pnl"] == "$0 (空仓)"
    assert rv_man.json()["item"]["actual_trades"] == 0
    assert "严格空仓" in rv_man.json()["item"]["manual_review"]

    # 重生成自动复盘后，手动复盘与实盘 PnL 完整保留
    rv_regen = client.get("/api/reviews/2026-12-04?regenerate=true")
    assert rv_regen.status_code == 200
    assert rv_regen.json()["item"]["actual_pnl"] == "$0 (空仓)"
    assert "严格空仓" in rv_regen.json()["item"]["manual_review"]

    # 5. 验证 /api/calendar 与 /api/packages/2026-12-04 完整返回计划、复盘与双口径 PnL
    cal = client.get("/api/calendar?month=2026-12")
    assert cal.status_code == 200
    d4 = cal.json()["days"]["2026-12-04"]
    assert d4["hasBriefing"] is True
    assert d4["hasHumanPlan"] is True
    assert d4["hasReviewDoc"] is True
    assert d4["hasManualReview"] is True
    assert d4["actualPnl"] == "$0 (空仓)"
    assert d4["actualTrades"] == 0
    assert d4["sysNetR"] is not None and d4["sysNetR"] >= 1.5
    assert d4["briefing"]["human_title"] == "人工调整 · 12-04 非农空仓"
    assert "严格空仓" in d4["review"]["manual_review"]

    pkg4 = client.get("/api/packages/2026-12-04")
    assert pkg4.status_code == 200
    assert pkg4.json()["briefing"]["has_human_version"] is True
    assert pkg4.json()["review"]["actual_pnl"] == "$0 (空仓)"


def test_full_universe_backtest_engine_and_csv(tmp_path: Path, monkeypatch) -> None:
    """验证全资产回测引擎：76 只标的清单、零前视回放、净值曲线、大类/形态拆解与 Excel CSV 导出。"""
    from datetime import datetime
    from trade_journal import backtest, db, market

    monkeypatch.setenv("TRADE_JOURNAL_DATA", str(tmp_path / "tj_bt"))
    monkeypatch.delenv("TRADE_JOURNAL_ADMIN_PASSWORD", raising=False)
    db_file = tmp_path / "tj_bt" / "journal.db"

    uni_all = backtest.build_universe_items("all")
    assert len(uni_all) >= 70
    groups = {x["group"] for x in uni_all}
    assert groups == {"macro", "etfs", "stocks"}

    app = app_mod.create_app(db_file)
    conn = db.connect(db_file)
    # 注入 GOLD 的 15m 看跌吞没下跌行情（触发 2R 止盈）
    base_ts = int(datetime(2026, 12, 4, 10, 0, tzinfo=db.CN).timestamp())
    bars_15m = []
    for k in range(55):
        t = base_ts - (55 - k) * 900
        px = 3600.0 + k * 2.0
        bars_15m.append({"time": t, "open": px - 2, "high": px + 3, "low": px - 4, "close": px, "volume": 500})
    bars_15m.append({"time": base_ts, "open": 3710.0, "high": 3718.0, "low": 3706.0, "close": 3715.0, "volume": 900})
    bars_15m.append({"time": base_ts + 900, "open": 3716.0, "high": 3720.0, "low": 3688.0, "close": 3692.0, "volume": 1500})
    for k in range(2, 12):
        px = 3688.0 - k * 14.0
        bars_15m.append({"time": base_ts + k * 900, "open": px + 4, "high": px + 6, "low": px - 6, "close": px - 2, "volume": 800})
    market.save_candles(conn, "GOLD", "15m", bars_15m, yahoo_sym="GC=F", exchange="CMX")
    conn.close()

    client = TestClient(app)
    r = client.get("/api/backtest?start_date=2026-12-01&end_date=2026-12-05&mode=matrix&universe=all")
    assert r.status_code == 200
    data = r.json()
    assert data["meta"]["symbolCount"] == len(uni_all)
    assert data["overall"]["total"] >= 1
    assert data["overall"]["netR"] >= 1.5
    assert len(data["equityCurve"]) >= 1
    assert any(g["group"] == "macro" and g["total"] >= 1 for g in data["byGroup"])

    rcsv = client.get("/api/backtest/export-csv?start_date=2026-12-01&end_date=2026-12-05&mode=matrix&universe=all")
    assert rcsv.status_code == 200
    assert rcsv.content.startswith(b"\xef\xbb\xbf")
    assert "P&L (R)".encode("utf-8") in rcsv.content














