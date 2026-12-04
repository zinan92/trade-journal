"""本地 K 线行情引擎：SQLite 缓存优先 + Yahoo Finance 自动拉取（美股 / 指数 / 期货 / 加密货币）+ Slash 命令解析 + CSV 导入。"""
from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from . import db

US_EASTERN = ZoneInfo("America/New_York")

# 常用别名 → Yahoo Finance 标准代码
SYMBOL_ALIASES: dict[str, tuple[str, str]] = {
    "SPX": ("^GSPC", "S&P 500 指数"),
    "SP500": ("^GSPC", "S&P 500 指数"),
    "NDX": ("^NDX", "Nasdaq 100 指数"),
    "IXIC": ("^IXIC", "Nasdaq 综合指数"),
    "DJI": ("^DJI", "道琼斯指数"),
    "道指": ("^DJI", "道琼斯指数"),
    "道琼斯": ("^DJI", "道琼斯指数"),
    "VIX": ("^VIX", "恐慌指数 VIX"),
    "DXY": ("DX-Y.NYB", "美元指数 DXY"),
    "US2Y": ("FRED:DGS2", "2年美债收益率"),
    "US10Y": ("^TNX", "10年美债收益率"),
    "US30Y": ("^TYX", "30年美债收益率"),
    "IGOV": ("IGOV", "非美主权债ETF(日/欧债)"),
    "USDJPY": ("JPY=X", "美元/日元"),
    "STOXX50": ("^STOXX50E", "欧洲斯托克 50"),
    "SSEC": ("000001.SS", "上证指数"),
    "N225": ("^N225", "日经 225"),
    "KOSPI": ("^KS11", "韩国 KOSPI"),
    "HSI": ("^HSI", "恒生指数"),
    "QQQ": ("QQQ", "Invesco QQQ Trust"),
    "TQQQ": ("TQQQ", "纳指3倍做多 ETF"),
    "SPY": ("SPY", "SPDR S&P 500 ETF"),
    "IWM": ("IWM", "Russell 2000 ETF"),
    "TLT": ("TLT", "20+ Year Treasury ETF"),
    "GLD": ("GLD", "SPDR Gold ETF"),
    "GOLD": ("GC=F", "黄金期货"),
    "黄金": ("GC=F", "黄金期货"),
    "XAU": ("GC=F", "黄金期货"),
    "XAUUSD": ("GC=F", "黄金期货"),
    "SILVER": ("SI=F", "白银期货"),
    "白银": ("SI=F", "白银期货"),
    "XAG": ("SI=F", "白银期货"),
    "WTI": ("CL=F", "WTI 原油期货"),
    "原油": ("CL=F", "WTI 原油期货"),
    "OIL": ("CL=F", "WTI 原油期货"),
    "SOX": ("^SOX", "费城半导体指数"),
    "SOXX": ("SOXX", "iShares 半导体 ETF"),
    "SMH": ("SMH", "VanEck 半导体 ETF"),
    "XLV": ("XLV", "美股医疗防御 ETF"),
    "XBI": ("XBI", "美股创新药 Biotech ETF"),
    "IBB": ("IBB", "纳斯达克生物科技 ETF"),
    "BUG": ("BUG", "Global X 网络安全 ETF"),
    "IGV": ("IGV", "美股软件 / SaaS ETF"),
    "UFO": ("UFO", "商业航天太空 ETF"),
    "ARKX": ("ARKX", "ARK 太空与国防 ETF"),
    "URA": ("URA", "核电与铀矿能源 ETF"),
    "XLE": ("XLE", "美股传统能源 ETF"),
    "XLP": ("XLP", "必选消费防御 ETF"),
    "EWY": ("EWY", "韩国市场 ETF"),
    "KORU": ("KORU", "韩国3倍做多 ETF"),
    "SCHD": ("SCHD", "美股红利防守 ETF"),
    "DRAM": ("DRAM", "Roundhill Memory ETF"),
    "EUV": ("EUV", "Corgi 光刻与半导体 ETF"),
    "CBRS": ("CBRS", "Cerebras Systems"),
    "ANT": ("ANT", "Anthropic"),
    "ANTHROPIC": ("ANT", "Anthropic"),
    "AVGO": ("AVGO", "博通 Broadcom"),
    "ANET": ("ANET", "Arista Networks"),
    "VRT": ("VRT", "Vertiv 液冷/电源"),
    "ETN": ("ETN", "Eaton 数据中心配电"),
    "GEV": ("GEV", "GE Vernova 电网/燃机"),
    "CEG": ("CEG", "Constellation 核电"),
    "CCJ": ("CCJ", "Cameco 铀矿"),
    "PANW": ("PANW", "Palo Alto 网安"),
    "CRWD": ("CRWD", "CrowdStrike 网安"),
    "NET": ("NET", "Cloudflare 边缘网络/网安"),
    "ZS": ("ZS", "Zscaler 零信任网安"),
    "CRM": ("CRM", "Salesforce 传统SaaS"),
    "FIG": ("FIG", "Figma 设计SaaS"),
    "ADBE": ("ADBE", "Adobe 创意SaaS"),
    "NOW": ("NOW", "ServiceNow 企业SaaS"),
    "SPCX": ("SPCX", "SpaceX 商业航天"),
    "SPACEX": ("SPCX", "SpaceX 商业航天"),
    "ASTS": ("ASTS", "AST SpaceMobile 卫星直连"),
    "LLY": ("LLY", "礼来 Eli Lilly"),
    "NVO": ("NVO", "诺和诺德 Novo Nordisk"),
    "MRNA": ("MRNA", "Moderna mRNA/AI制药"),
    "PFE": ("PFE", "辉瑞 Pfizer"),
    "RXRX": ("RXRX", "Recursion AI制药"),
    "TEM": ("TEM", "Tempus AI 医疗数据"),
    "SDGR": ("SDGR", "Schrödinger 计算制药"),
    "ISRG": ("ISRG", "直觉外科 手术机器人"),
    "PG": ("PG", "宝洁 Procter & Gamble"),
    "COST": ("COST", "好市多 Costco"),
    "WMT": ("WMT", "沃尔玛 Walmart"),
    "MU": ("MU", "美光科技 Micron"),
    "美光": ("MU", "美光科技 Micron"),
    "SNDK": ("SNDK", "闪迪 Sandisk"),
    "闪迪": ("SNDK", "闪迪 Sandisk"),
    "WDC": ("WDC", "西部数据 Western Digital"),
    "HYNIX": ("000660.KS", "SK 海力士"),
    "海力士": ("000660.KS", "SK 海力士"),
    "000660.KS": ("000660.KS", "SK 海力士"),
    "NBIS": ("NBIS", "Nebius Group"),
    "LITE": ("LITE", "Lumentum 光模块"),
    "COHR": ("COHR", "Coherent 光模块"),
    "GLW": ("GLW", "康宁 Corning"),
    "MRVL": ("MRVL", "迈威尔 Marvell"),
    "AMD": ("AMD", "AMD 超威"),
    "INTC": ("INTC", "英特尔 Intel"),
    "TSM": ("TSM", "台积电 TSMC"),
    "ASML": ("ASML", "阿斯麦 ASML"),
    "AMAT": ("AMAT", "应用材料 Applied Materials"),
    "LRCX": ("LRCX", "拉姆研究 Lam Research"),
    "QCOM": ("QCOM", "高通 Qualcomm"),
    "RKLB": ("RKLB", "Rocket Lab 商业航天"),
    "HOOD": ("HOOD", "Robinhood"),
    "VST": ("VST", "Vistra AI 核电"),
    "PDD": ("PDD", "拼多多 PDD"),
    "PLTR": ("PLTR", "Palantir"),
    "KO": ("KO", "可口可乐 Coca-Cola"),
    "标普": ("^GSPC", "S&P 500 指数"),
    "纳指": ("^NDX", "Nasdaq 100 指数"),
    "英伟达": ("NVDA", "NVIDIA"),
    "比特币": ("BTC-USD", "Bitcoin / USD"),
    "以太坊": ("ETH-USD", "Ethereum / USD"),
    "恐慌指数": ("^VIX", "恐慌指数 VIX"),
    "ES": ("ES=F", "标普500 迷你期货"),
    "NQ": ("NQ=F", "纳指100 迷你期货"),
    "YM": ("YM=F", "道指 迷你期货"),
    "BTC": ("BTC-USD", "Bitcoin / USD"),
    "BTCUSD": ("BTC-USD", "Bitcoin / USD"),
    "BTCUSDT": ("BTC-USD", "Bitcoin / USD"),
    "ETH": ("ETH-USD", "Ethereum / USD"),
    "ETHUSD": ("ETH-USD", "Ethereum / USD"),
    "ETHUSDT": ("ETH-USD", "Ethereum / USD"),
    "SOL": ("SOL-USD", "Solana / USD"),
    "SOLUSD": ("SOL-USD", "Solana / USD"),
    "SOLUSDT": ("SOL-USD", "Solana / USD"),
    "NVDA": ("NVDA", "NVIDIA"),
    "TSLA": ("TSLA", "Tesla"),
    "AAPL": ("AAPL", "Apple"),
    "MSFT": ("MSFT", "Microsoft"),
    "META": ("META", "Meta"),
    "AMZN": ("AMZN", "Amazon"),
    "GOOG": ("GOOG", "Alphabet"),
    "GOOGL": ("GOOGL", "Alphabet"),
    "COIN": ("COIN", "Coinbase"),
    "MSTR": ("MSTR", "MicroStrategy"),
}

VALID_INTERVALS = ("5m", "15m", "30m", "1h", "4h", "1d", "1wk")
INTRADAY_INTERVALS = ("5m", "15m", "30m", "1h", "4h")

# 美股三大现金指数在日内（4h/15m 等）仅报价 6.5 小时，自动切换为 23 小时连续交易的 CME 期货合约
INTRADAY_FUTURES_MAP: dict[str, str] = {
    "SPX": "ES=F",
    "NDX": "NQ=F",
    "DJI": "YM=F",
}

INTERVAL_STEP_SECONDS: dict[str, int] = {
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
}

# 各周期默认拉取区间与缓存有效期（秒）
INTERVAL_CFG: dict[str, tuple[str, str, int]] = {
    # interval: (yahoo_interval, default_range, ttl_seconds)
    "5m": ("5m", "5d", 180),
    "15m": ("15m", "1mo", 300),
    "30m": ("30m", "1mo", 600),
    "1h": ("60m", "3mo", 900),
    "4h": ("60m", "6mo", 1800),  # 由 1h 自动聚合为 4h
    "1d": ("1d", "2y", 3600),    # 2 年日线确保 EMA200 充分预热
    "1wk": ("1wk", "10y", 7200), # 10 年周线确保 EMA200 充分预热
}


class MarketError(RuntimeError):
    """给用户看的清晰中文行情错误。"""


CN_CANONICAL: dict[str, str] = {
    "黄金": "GOLD",
    "白银": "SILVER",
    "原油": "WTI",
    "标普": "SPX",
    "道指": "DJI",
    "道琼斯": "DJI",
    "纳指": "NDX",
    "英伟达": "NVDA",
    "美光": "MU",
    "闪迪": "SNDK",
    "海力士": "HYNIX",
    "比特币": "BTC",
    "以太坊": "ETH",
    "恐慌指数": "VIX",
    "ANTHROPIC": "ANT",
}


def normalize_symbol(raw: str) -> tuple[str, str, str]:
    """返回 (展示代号, Yahoo 代码, 中文/简称说明)。"""
    cleaned = re.sub(r"^[/$\s]+", "", (raw or "").strip()).upper()
    cleaned = CN_CANONICAL.get(cleaned, cleaned)
    if not cleaned:
        cleaned = "SPX"
    if cleaned in SYMBOL_ALIASES:
        y_sym, label = SYMBOL_ALIASES[cleaned]
        return cleaned, y_sym, label
    return cleaned, cleaned, cleaned


def parse_slash_command(raw: str) -> dict[str, Any]:
    """解析类似 '/SPX'、'/QQQ 15m'、'/BTC 4h'、'/NVDA 1d'、'/tv' 的斜杠命令。"""
    text = (raw or "").strip()
    if not text:
        return {"action": "chart", "symbol": "SPX", "interval": "15m", "force": False}
    parts = [p for p in re.split(r"\s+", text) if p]
    head = parts[0].lstrip("/$").upper()
    if head in ("TV", "SCREENSHOT", "IMG"):
        return {"action": "tv", "raw": text}

    sym, yahoo_sym, label = normalize_symbol(head)
    interval = "15m"
    force = False
    for tok in parts[1:]:
        low = tok.lower()
        if low in VALID_INTERVALS:
            interval = low
        elif low in ("1m",):
            interval = "5m"
        elif low in ("d", "day", "daily"):
            interval = "1d"
        elif low in ("w", "wk", "week", "weekly"):
            interval = "1wk"
        elif low in ("h", "60m"):
            interval = "1h"
        elif low in ("refresh", "reload", "--force", "-f"):
            force = True
    return {
        "action": "chart",
        "symbol": sym,
        "yahooSymbol": yahoo_sym,
        "label": label,
        "interval": interval,
        "force": force,
    }


def is_us_equity_symbol(yahoo_sym: str) -> bool:
    """判断是否为美股现货/ETF（区别于指数 ^、期货 =F、加密 -USD、韩/港/A股后缀）。"""
    s = (yahoo_sym or "").strip().upper()
    if not s or s.startswith("^") or s.endswith("=F") or "-USD" in s:
        return False
    if "." in s and not s.endswith(".B") and not s.endswith(".A"):
        return False
    return True


def has_alpaca_overnight() -> bool:
    return bool((os.environ.get("ALPACA_API_KEY") or "").strip() and (os.environ.get("ALPACA_SECRET_KEY") or "").strip())


def _clean_extended_spikes(bars: list[dict[str, Any]], *, is_us_equity: bool = True) -> list[dict[str, Any]]:
    """清洗美股盘前/盘后 V=0 异常毛刺（保留真实财报跳空与盘中正常波动）：
    1) 孤立假跳空棒：V=0 且相对前收偏离 >=3%，而紧邻下一根立刻回到前收 ±1.5% 内 → 剔除；
    2) 孤立假插针影线：V=0 且上下影线超出实体 >=2.5% → 将假影线收回到实体边界。
    """
    if not is_us_equity or len(bars) < 2:
        return bars
    ordered = sorted(bars, key=lambda b: int(b["time"]))
    cleaned: list[dict[str, Any]] = []
    n = len(ordered)
    for i, raw in enumerate(ordered):
        b = dict(raw)
        vol = float(b.get("volume") or 0.0)
        if vol <= 0.0 and i > 0:
            prev_c = float(cleaned[-1]["close"]) if cleaned else float(ordered[i - 1]["close"])
            if prev_c > 0:
                if i + 1 < n:
                    next_o = float(ordered[i + 1]["open"])
                    reverts = abs(next_o - prev_c) / prev_c <= 0.015
                    close_dev = abs(float(b["close"]) - prev_c) / prev_c
                    open_dev = abs(float(b["open"]) - prev_c) / prev_c
                    if reverts and (close_dev >= 0.03 or open_dev >= 0.03):
                        continue

                body_hi = max(float(b["open"]), float(b["close"]))
                body_lo = min(float(b["open"]), float(b["close"]))
                if body_hi > 0 and (float(b["high"]) - body_hi) / body_hi >= 0.025:
                    b["high"] = body_hi
                if body_lo > 0 and (body_lo - float(b["low"])) / body_lo >= 0.025:
                    b["low"] = body_lo
        cleaned.append(b)
    return cleaned


def _filter_rth_bars(bars: list[dict[str, Any]], interval: str, yahoo_sym: str) -> list[dict[str, Any]]:
    """仅保留美股常规盘中时段（09:30–16:00 ET；4h 模式保留 08:00 与 12:00 ET 常规主盘段）。"""
    if interval not in INTRADAY_INTERVALS or not is_us_equity_symbol(yahoo_sym):
        return bars
    out: list[dict[str, Any]] = []
    for b in bars:
        dt_et = datetime.fromtimestamp(int(b["time"]), tz=US_EASTERN)
        if interval == "4h":
            if dt_et.hour in (8, 9, 10, 11, 12, 13, 14, 15):
                out.append(b)
        else:
            mins = dt_et.hour * 60 + dt_et.minute
            if 9 * 60 + 30 <= mins < 16 * 60:
                out.append(b)
    return out if len(out) >= 2 else bars


def _aggregate_4h(bars: list[dict[str, Any]], *, align_et: bool = False) -> list[dict[str, Any]]:
    buckets: dict[int, dict[str, Any]] = {}
    for b in bars:
        ts = int(b["time"])
        if align_et:
            dt_et = datetime.fromtimestamp(ts, tz=US_EASTERN)
            aligned = dt_et.replace(hour=(dt_et.hour // 4) * 4, minute=0, second=0, microsecond=0)
            bt = int(aligned.timestamp())
        else:
            bt = (ts // 14400) * 14400
        if bt not in buckets:
            buckets[bt] = {
                "time": bt,
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b.get("volume", 0.0),
            }
        else:
            cur = buckets[bt]
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] += b.get("volume", 0.0)
    return [buckets[k] for k in sorted(buckets.keys())]


def _normalize_bars(bars: list[dict[str, Any]], interval: str, *, is_us_equity: bool = False) -> list[dict[str, Any]]:
    """按周期对齐时间戳、清洗盘外异常毛刺并去重，防止实时跳动时间戳在 SQLite 里堆积成重复条形码蜡烛。"""
    if not bars:
        return []
    ordered = sorted(bars, key=lambda b: int(b["time"]))
    if interval in INTRADAY_INTERVALS and is_us_equity:
        ordered = _clean_extended_spikes(ordered, is_us_equity=True)
    if interval == "4h":
        return _aggregate_4h(ordered, align_et=is_us_equity)

    buckets: dict[int, dict[str, Any]] = {}
    if interval == "1d":
        for b in ordered:
            bt = (int(b["time"]) // 86400) * 86400
            buckets[bt] = {
                "time": bt,
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b.get("volume", 0.0),
            }
        return [buckets[k] for k in sorted(buckets.keys())]

    if interval == "1wk":
        for b in ordered:
            dt = datetime.fromtimestamp(int(b["time"]), tz=timezone.utc)
            monday = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
            monday_ts = int(monday.timestamp()) - dt.weekday() * 86400
            buckets[monday_ts] = {
                "time": monday_ts,
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b.get("volume", 0.0),
            }
        return [buckets[k] for k in sorted(buckets.keys())]

    step = INTERVAL_STEP_SECONDS.get(interval)
    if not step:
        return ordered
    for b in ordered:
        bt = (int(b["time"]) // step) * step
        if bt not in buckets:
            buckets[bt] = {
                "time": bt,
                "open": b["open"],
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "volume": b.get("volume", 0.0),
            }
        else:
            cur = buckets[bt]
            cur["high"] = max(cur["high"], b["high"])
            cur["low"] = min(cur["low"], b["low"])
            cur["close"] = b["close"]
            cur["volume"] = max(cur["volume"], b.get("volume", 0.0))
    return [buckets[k] for k in sorted(buckets.keys())]


def _fetch_alpaca_overnight_bars(symbol: str, interval: str) -> list[dict[str, Any]]:
    """可选：若配置了免费 Alpaca Data API Key，拉取 Blue Ocean ATS 夜盘（20:00–04:00 ET）K 线补齐 24 小时连续图。"""
    api_key = (os.environ.get("ALPACA_API_KEY") or "").strip()
    secret_key = (os.environ.get("ALPACA_SECRET_KEY") or "").strip()
    if not api_key or not secret_key or interval not in INTRADAY_INTERVALS:
        return []

    tf_map = {"5m": "5Min", "15m": "15Min", "30m": "30Min", "1h": "1Hour", "4h": "1Hour"}
    days_map = {"5m": 5, "15m": 25, "30m": 30, "1h": 60, "4h": 120}
    tf = tf_map.get(interval)
    if not tf:
        return []

    now_utc = datetime.now(timezone.utc)
    # 免费层延迟 15 分钟，end 退后 16 分钟避免触发付费实时订阅校验错误
    end_dt = now_utc - timedelta(minutes=16)
    start_dt = end_dt - timedelta(days=days_map[interval])
    try:
        r = httpx.get(
            "https://data.alpaca.markets/v2/stocks/bars",
            params={
                "symbols": symbol,
                "timeframe": tf,
                "start": start_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": end_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "feed": "boats",
                "limit": 10000,
            },
            headers={
                "APCA-API-KEY-ID": api_key,
                "APCA-API-SECRET-KEY": secret_key,
            },
            timeout=10.0,
        )
        if r.status_code >= 400:
            return []
        raw_bars = ((r.json().get("bars") or {}).get(symbol)) or []
    except (httpx.HTTPError, ValueError):
        return []

    out: list[dict[str, Any]] = []
    for item in raw_bars:
        t_raw = str(item.get("t") or "")
        if not t_raw:
            continue
        try:
            dt = datetime.fromisoformat(t_raw.replace("Z", "+00:00"))
            dt_et = dt.astimezone(US_EASTERN)
            # 仅取夜盘 20:00–04:00 ET，与 Yahoo 04:00–20:00 ET 无缝拼接
            if not (dt_et.hour >= 20 or dt_et.hour < 4):
                continue
            out.append(
                {
                    "time": int(dt.timestamp()),
                    "open": round(float(item["o"]), 4),
                    "high": round(float(item["h"]), 4),
                    "low": round(float(item["l"]), 4),
                    "close": round(float(item["c"]), 4),
                    "volume": float(item.get("v") or 0.0),
                }
            )
        except (KeyError, ValueError, TypeError):
            continue
    return out


_YAHOO_RATE_LIMITED_UNTIL: float = 0.0


def _fetch_fred_yield_candles(series_id: str, sym: str, label: str, interval: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """从 FRED 公开 CSV 拉取国债收益率（如 DGS2 两年期美债收益率），聚合为日线或周线 K 线。"""
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    try:
        r = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12.0)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        raise MarketError(f"FRED 收益率拉取失败（{series_id}）：{exc}") from exc

    pts: list[tuple[datetime, float]] = []
    for line in r.text.splitlines()[1:]:
        parts = line.strip().split(",")
        if len(parts) < 2 or not parts[1] or parts[1] == ".":
            continue
        try:
            dt = datetime.strptime(parts[0], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            val = float(parts[1])
            pts.append((dt, val))
        except ValueError:
            continue
    if not pts:
        raise MarketError(f"FRED 收益率数据为空：{series_id}")

    if interval == "1wk":
        buckets: dict[tuple[int, int], list[tuple[datetime, float]]] = {}
        for dt, val in pts[-2600:]:
            iso = dt.isocalendar()
            buckets.setdefault((iso.year, iso.week), []).append((dt, val))
        bars = []
        for k in sorted(buckets.keys()):
            grp = buckets[k]
            vals = [v for _, v in grp]
            bars.append({
                "time": int(grp[0][0].timestamp()),
                "open": round(vals[0], 3),
                "high": round(max(vals), 3),
                "low": round(min(vals), 3),
                "close": round(vals[-1], 3),
                "volume": 0.0,
            })
        bars = bars[-380:]
    else:
        bars = []
        prev_v = pts[-520][1] if len(pts) >= 520 else pts[0][1]
        for dt, val in pts[-520:]:
            bars.append({
                "time": int(dt.timestamp()),
                "open": round(prev_v, 3),
                "high": round(max(prev_v, val), 3),
                "low": round(min(prev_v, val), 3),
                "close": round(val, 3),
                "volume": 0.0,
            })
            prev_v = val

    meta = {
        "symbol": sym,
        "yahoo_sym": f"FRED:{series_id}",
        "label": label,
        "exchange": "FRED",
        "currency": "%",
    }
    return bars, meta


def fetch_yahoo_candles(symbol: str, interval: str = "15m", range_str: str = "") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import time

    global _YAHOO_RATE_LIMITED_UNTIL
    sym, yahoo_sym, label = normalize_symbol(symbol)
    iv = interval if interval in INTERVAL_CFG else "15m"
    if yahoo_sym.startswith("FRED:"):
        return _fetch_fred_yield_candles(yahoo_sym.split(":", 1)[1], sym, label, iv)

    if time.time() < _YAHOO_RATE_LIMITED_UNTIL:
        raise MarketError("Yahoo Finance 限流冷却中，已快速回退本地缓存")

    y_iv, default_rg, _ttl = INTERVAL_CFG[iv]
    rg = range_str or default_rg
    is_intraday = iv in INTRADAY_INTERVALS
    fetch_sym = INTRADAY_FUTURES_MAP.get(sym, yahoo_sym) if is_intraday else yahoo_sym

    hosts = (
        "query1.finance.yahoo.com",
        "query2.finance.yahoo.com",
        "query1.finance.yahoo.com",
        "query2.finance.yahoo.com",
        "query1.finance.yahoo.com",
    )
    last_err: str = ""
    resp: httpx.Response | None = None
    for idx, host in enumerate(hosts):
        url = f"https://{host}/v8/finance/chart/{fetch_sym}"
        try:
            r = httpx.get(
                url,
                params={
                    "interval": y_iv,
                    "range": rg,
                    "includePrePost": "true" if is_intraday else "false",
                },
                headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "Connection": "close"},
                timeout=12.0,
            )
            if r.status_code < 400:
                resp = r
                _YAHOO_RATE_LIMITED_UNTIL = 0.0
                break
            last_err = f"HTTP {r.status_code}"
            if r.status_code == 429:
                _YAHOO_RATE_LIMITED_UNTIL = time.time() + 120.0
                break
            if r.status_code in (400, 404):
                break
        except httpx.HTTPError as exc:
            last_err = str(exc)
        if idx < len(hosts) - 1:
            time.sleep(0.35 * (idx + 1))

    if resp is None:
        raise MarketError(f"拉取 {sym} 行情失败（已自动重试 {len(hosts)} 次）：{last_err}")

    data = resp.json()
    results = (data.get("chart") or {}).get("result") or []
    if not results:
        err = (data.get("chart") or {}).get("error") or {}
        raise MarketError(f"未找到标的 {sym}：{err.get('description') or '无行情数据'}")

    res = results[0]
    meta = res.get("meta") or {}
    timestamps = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []

    bars: list[dict[str, Any]] = []
    for i, ts in enumerate(timestamps):
        if i >= len(closes) or closes[i] is None or opens[i] is None or highs[i] is None or lows[i] is None:
            continue
        bars.append(
            {
                "time": int(ts),
                "open": round(float(opens[i]), 4),
                "high": round(float(highs[i]), 4),
                "low": round(float(lows[i]), 4),
                "close": round(float(closes[i]), 4),
                "volume": float(vols[i] or 0) if i < len(vols) else 0.0,
            }
        )

    us_eq = is_us_equity_symbol(fetch_sym)
    if is_intraday and us_eq and has_alpaca_overnight():
        overnight_bars = _fetch_alpaca_overnight_bars(fetch_sym, iv)
        if overnight_bars:
            bars.extend(overnight_bars)

    bars = _normalize_bars(bars, iv, is_us_equity=us_eq)

    if not bars:
        raise MarketError(f"{sym} ({iv}) 暂无有效 K 线数据")

    return bars, {
        "symbol": sym,
        "yahoo_sym": fetch_sym,
        "label": meta.get("shortName") or label,
        "currency": meta.get("currency") or "USD",
        "exchange": meta.get("exchangeName") or "",
    }


def save_candles(
    conn: sqlite3.Connection,
    symbol: str,
    interval: str,
    bars: list[dict[str, Any]],
    *,
    yahoo_sym: str = "",
    currency: str = "USD",
    exchange: str = "",
    replace_overlap: bool = True,
) -> int:
    sym, default_y, _ = normalize_symbol(symbol)
    target_y = yahoo_sym or default_y
    clean_bars = _normalize_bars(bars, interval, is_us_equity=is_us_equity_symbol(target_y))
    with db.DB_LOCK:
        if replace_overlap and clean_bars:
            min_ts = min(int(b["time"]) for b in clean_bars)
            conn.execute(
                "DELETE FROM candles WHERE symbol=? AND interval=? AND ts>=?",
                (sym, interval, min_ts),
            )
        conn.executemany(
            """
            INSERT OR REPLACE INTO candles(symbol, interval, ts, open, high, low, close, volume)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(sym, interval, int(b["time"]), b["open"], b["high"], b["low"], b["close"], b.get("volume", 0.0)) for b in clean_bars],
        )
        cnt = conn.execute("SELECT COUNT(*) FROM candles WHERE symbol=? AND interval=?", (sym, interval)).fetchone()[0]
        conn.execute(
            """
            INSERT OR REPLACE INTO cache_meta(symbol, interval, yahoo_sym, currency, exchange, bar_count, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (sym, interval, yahoo_sym or default_y, currency, exchange, cnt, db.now_iso()),
        )
        conn.commit()
    return int(cnt)


def _cache_only_mode() -> bool:
    return (os.environ.get("TRADE_JOURNAL_CACHE_ONLY") or "").strip().lower() in ("1", "true", "yes", "on")


def get_candles(
    conn: sqlite3.Connection,
    symbol: str,
    interval: str = "15m",
    *,
    force: bool = False,
    allow_network: bool = True,
    extended: bool = True,
) -> dict[str, Any]:
    """SQLite 缓存优先；未命中或过期时自动拉取并落盘。"""
    sym, yahoo_sym, label = normalize_symbol(symbol)
    iv = interval if interval in INTERVAL_CFG else "15m"
    _y_iv, _rg, ttl = INTERVAL_CFG[iv]

    meta_row = conn.execute("SELECT * FROM cache_meta WHERE symbol=? AND interval=?", (sym, iv)).fetchone()
    stale = True
    if meta_row and not force:
        try:
            fetched = datetime.fromisoformat(meta_row["fetched_at"])
            age = (datetime.now(fetched.tzinfo or timezone.utc) - fetched).total_seconds()
            stale = age > ttl
        except ValueError:
            stale = True

    source = "cache"
    if (stale or not meta_row) and allow_network and not _cache_only_mode():
        try:
            bars, info = fetch_yahoo_candles(sym, iv)
            save_candles(
                conn,
                sym,
                iv,
                bars,
                yahoo_sym=info["yahoo_sym"],
                currency=info["currency"],
                exchange=info["exchange"],
            )
            source = "live"
            meta_row = conn.execute("SELECT * FROM cache_meta WHERE symbol=? AND interval=?", (sym, iv)).fetchone()
        except MarketError:
            if not meta_row:
                raise
            source = "cache_fallback"

    rows = conn.execute(
        "SELECT ts, open, high, low, close, volume FROM candles WHERE symbol=? AND interval=? ORDER BY ts ASC",
        (sym, iv),
    ).fetchall()
    if not rows:
        raise MarketError(f"本地库里暂无 {sym} ({iv}) 数据，请检查代码或点击刷新行情")

    effective_yahoo = meta_row["yahoo_sym"] if meta_row else yahoo_sym
    candles = [
        {
            "time": int(r["ts"]),
            "open": float(r["open"]),
            "high": float(r["high"]),
            "low": float(r["low"]),
            "close": float(r["close"]),
            "volume": float(r["volume"]),
        }
        for r in rows
    ]
    if iv in INTRADAY_INTERVALS and is_us_equity_symbol(effective_yahoo):
        candles = _clean_extended_spikes(candles, is_us_equity=True)
        if not extended:
            candles = _filter_rth_bars(candles, iv, effective_yahoo)

    last = candles[-1]
    prev = candles[-2] if len(candles) >= 2 else last
    chg = last["close"] - prev["close"]
    chg_pct = (chg / prev["close"] * 100.0) if prev["close"] else 0.0

    return {
        "symbol": sym,
        "yahooSymbol": effective_yahoo,
        "label": label,
        "interval": iv,
        "extended": extended,
        "currency": meta_row["currency"] if meta_row else "USD",
        "exchange": meta_row["exchange"] if meta_row else "",
        "source": source,
        "fetchedAt": meta_row["fetched_at"] if meta_row else "",
        "barCount": len(candles),
        "lastPrice": last["close"],
        "change": round(chg, 4),
        "changePct": round(chg_pct, 2),
        "candles": candles,
    }


def prefetch_candles_batch(
    conn: sqlite3.Connection,
    symbols: list[str],
    interval: str = "1d",
    *,
    force: bool = False,
    allow_network: bool = True,
    extended: bool = True,
    max_workers: int = 10,
) -> dict[str, dict[str, Any]]:
    """并发拉取多标的 K 线（仅网络请求进线程池，SQLite 读写全部留在主线程），命中本地缓存直接秒返。"""
    iv = interval if interval in INTERVAL_CFG else "1d"
    _y_iv, _rg, ttl = INTERVAL_CFG[iv]

    norm_list: list[str] = []
    for raw in symbols:
        sym, _, _ = normalize_symbol(raw)
        if sym not in norm_list:
            norm_list.append(sym)

    to_fetch: list[str] = []
    if allow_network and not _cache_only_mode():
        for sym in norm_list:
            if force:
                to_fetch.append(sym)
                continue
            meta_row = conn.execute("SELECT fetched_at FROM cache_meta WHERE symbol=? AND interval=?", (sym, iv)).fetchone()
            if not meta_row:
                to_fetch.append(sym)
                continue
            try:
                fetched = datetime.fromisoformat(meta_row["fetched_at"])
                age = (datetime.now(fetched.tzinfo or timezone.utc) - fetched).total_seconds()
                if age > ttl:
                    to_fetch.append(sym)
            except ValueError:
                to_fetch.append(sym)

    if to_fetch:
        fetched_results: list[tuple[str, list[dict[str, Any]], dict[str, Any]]] = []
        with ThreadPoolExecutor(max_workers=min(max_workers, len(to_fetch))) as pool:
            futs = {pool.submit(fetch_yahoo_candles, sym, iv): sym for sym in to_fetch}
            for fut in as_completed(futs):
                sym = futs[fut]
                try:
                    bars, info = fut.result()
                    fetched_results.append((sym, bars, info))
                except MarketError:
                    continue
        for sym, bars, info in fetched_results:
            save_candles(
                conn,
                sym,
                iv,
                bars,
                yahoo_sym=info["yahoo_sym"],
                currency=info["currency"],
                exchange=info["exchange"],
            )

    out: dict[str, dict[str, Any]] = {}
    for sym in norm_list:
        try:
            out[sym] = get_candles(conn, sym, iv, force=False, allow_network=False, extended=extended)
        except MarketError:
            continue
    return out


def import_csv_ohlcv(conn: sqlite3.Connection, symbol: str, interval: str, csv_text: str) -> int:
    """支持直接导入 TradingView / 券商导出的标准 OHLCV CSV 到本地 SQLite K 线库。"""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    bars: list[dict[str, Any]] = []
    for row in reader:
        low = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        t_raw = low.get("time") or low.get("timestamp") or low.get("date") or low.get("datetime") or ""
        if not t_raw:
            continue
        ts: int | None = None
        if re.fullmatch(r"\d{10,13}", t_raw):
            val = int(t_raw)
            ts = val // 1000 if val > 10_000_000_000 else val
        else:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(t_raw[:19], fmt).replace(tzinfo=timezone.utc)
                    ts = int(dt.timestamp())
                    break
                except ValueError:
                    continue
        if ts is None:
            continue
        try:
            bars.append(
                {
                    "time": ts,
                    "open": float(low["open"]),
                    "high": float(low["high"]),
                    "low": float(low["low"]),
                    "close": float(low["close"]),
                    "volume": float(low.get("volume") or 0),
                }
            )
        except (KeyError, ValueError):
            continue
    if not bars:
        raise MarketError("CSV 中未解析出有效 OHLCV 行（需包含 time/date, open, high, low, close 列）")
    return save_candles(conn, symbol, interval, bars, exchange="CSV Import")


def list_cache_summary(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT symbol, interval, yahoo_sym, currency, exchange, bar_count, fetched_at FROM cache_meta ORDER BY fetched_at DESC"
    ).fetchall()
    return [dict(r) for r in rows]


def quick_symbols() -> list[dict[str, str]]:
    featured = ["SPX", "QQQ", "SPY", "NVDA", "TSLA", "AAPL", "BTC", "ETH", "SOL", "GOLD", "TLT", "VIX", "ES", "NQ"]
    return [{"symbol": s, "yahoo": SYMBOL_ALIASES[s][0], "label": SYMBOL_ALIASES[s][1]} for s in featured]


def get_multi_asset_snapshot(
    conn: sqlite3.Connection,
    symbols: list[str],
    *,
    days: int = 14,
    force: bool = False,
) -> dict[str, Any]:
    """一次拉取多资产日线并归一化涨跌幅，专门用于宏观大波动 / 跨市场暴跌与反转快照图。"""
    clean_syms: list[str] = []
    for raw in symbols or ["NDX", "SPX", "NVDA", "BTC", "GOLD"]:
        sym, _, _ = normalize_symbol(raw)
        if sym not in clean_syms:
            clean_syms.append(sym)
    clean_syms = clean_syms[:8]

    palette = ["#2563eb", "#16a34a", "#dc2626", "#d97706", "#7c3aed", "#0891b2", "#db2777", "#4b5563"]
    assets: list[dict[str, Any]] = []
    for idx, sym in enumerate(clean_syms):
        try:
            data = get_candles(conn, sym, "1d", force=force)
        except MarketError:
            continue
        bars = data["candles"][-max(7, min(days, 60)) :]
        if len(bars) < 2:
            continue
        base_close = bars[0]["close"] or 1.0
        # 计算：窗口期最大回撤（从高点到最低点）、最近 5 根前跌势低点、以及最新一根相对前一根的涨跌幅
        peak = max(b["high"] for b in bars)
        trough = min(b["low"] for b in bars)
        peak_to_trough = round(((trough - peak) / peak) * 100.0, 2) if peak else 0.0
        last = bars[-1]
        prev = bars[-2]
        day_chg = round(((last["close"] - prev["close"]) / prev["close"]) * 100.0, 2) if prev["close"] else 0.0
        # 近似上周单周变化（倒数第 6 根到倒数第 2 根，覆盖周一至周五）
        wk_bars = bars[-6:-1] if len(bars) >= 6 else bars[:-1]
        wk_chg = 0.0
        if len(wk_bars) >= 2 and wk_bars[0]["open"]:
            wk_chg = round(((wk_bars[-1]["close"] - wk_bars[0]["open"]) / wk_bars[0]["open"]) * 100.0, 2)

        series = [
            {"time": b["time"], "value": round(((b["close"] - base_close) / base_close) * 100.0, 2), "close": b["close"]}
            for b in bars
        ]
        assets.append(
            {
                "symbol": sym,
                "label": data["label"],
                "color": palette[idx % len(palette)],
                "lastPrice": last["close"],
                "dayChangePct": day_chg,
                "prevWeekPct": wk_chg,
                "maxDrawdownPct": peak_to_trough,
                "lowPrice": trough,
                "highPrice": peak,
                "series": series,
            }
        )
    return {"days": days, "assets": assets}
