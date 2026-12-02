#!/usr/bin/env python3
"""从本地常开 Mac 刷新公开 OHLCV 行情，并安全热同步到云端 Trade Journal 服务器。

设计边界：
- 仅同步公开的 `candles` 与 `cache_meta` 两张行情表，绝不读取或上传任何个人复盘日记、盘前计划、铁律或教练对话。
- 默认只增量同步最近 30 天内的 K 线（gzip 后仅 ~200-400 KB），通过单条 SSH 管道直传并在远端 SQLite WAL 事务内热合并，无需重启服务、访客零中断。

用法：
  SYNC_SSH_TARGET=ubuntu@<server-ip> PYTHONPATH=src python3 scripts/sync_candles_to_server.py
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from trade_journal import db, market, morning, signals  # noqa: E402


def refresh_local_core(intervals: list[str], force: bool = True) -> dict[str, object]:
    """极速刷新 6 大核心监控资产（NDX/SPX/GOLD/SILVER/WTI/BTC）的 5m/15m/4h K 线（约 3–5 秒）。"""
    symbols = list(signals.CORE_SIGNAL_SYMBOLS)
    tasks = [(sym, iv) for sym in symbols for iv in intervals]
    ok = 0
    failed = 0

    def _fetch_one(sym: str, iv: str) -> bool:
        c = db.connect()
        try:
            market.get_candles(c, sym, iv, force=force, allow_network=True, extended=False)
            return True
        except Exception:
            return False
        finally:
            c.close()

    # 初始化一次 DB 结构
    init_conn = db.connect()
    db.init_db(init_conn)
    init_conn.close()

    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_fetch_one, sym, iv) for sym, iv in tasks]
        for fut in as_completed(futs):
            if fut.result():
                ok += 1
            else:
                failed += 1
    return {"mode": "core-only", "symbols": symbols, "intervals": intervals, "ok": ok, "failed": failed}


def refresh_local_market(intervals: list[str], force: bool = True) -> dict[str, object]:
    """刷新本机 SQLite 中的 48 标的公开行情与 VIX 体温计。"""
    conn = db.connect()
    db.init_db(conn)
    try:
        summary = morning.build_morning_summary(conn, force=force)
        vix_price = (summary.get("vix") or {}).get("price")
        stock_cnt = (summary.get("thermometer") or {}).get("totalCount")
        for iv in intervals:
            if iv == "1d":
                continue  # 已由 build_morning_summary 刷新
            iv_force = force if iv != "1wk" else False
            morning.build_morning_charts(conn, interval=iv, force=iv_force)
        return {"vix": vix_price, "stocks": stock_cnt, "intervals": intervals}
    finally:
        conn.close()


def export_public_candles(
    src_db: Path,
    dst_db: Path,
    recent_days: int = 30,
    symbols_filter: list[str] | None = None,
) -> tuple[int, int]:
    """仅导出 candles（默认最近 N 天增量，0=全量）与 cache_meta 两张公开行情表。"""
    src = sqlite3.connect(str(src_db), timeout=30.0)
    dst = sqlite3.connect(str(dst_db))
    try:
        counts: dict[str, int] = {}
        cutoff = int(time.time()) - recent_days * 86400 if recent_days > 0 else 0
        sym_tuple = tuple(symbols_filter) if symbols_filter else None
        for tbl in ("candles", "cache_meta"):
            row = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()
            if not row:
                raise RuntimeError(f"源数据库缺少表: {tbl}")
            dst.execute(row[0])
            if tbl == "candles":
                if sym_tuple and cutoff > 0:
                    ph_s = ",".join("?" * len(sym_tuple))
                    rows = src.execute(
                        f"SELECT * FROM candles WHERE symbol IN ({ph_s}) AND ts >= ?",
                        (*sym_tuple, cutoff),
                    ).fetchall()
                elif sym_tuple:
                    ph_s = ",".join("?" * len(sym_tuple))
                    rows = src.execute(f"SELECT * FROM candles WHERE symbol IN ({ph_s})", sym_tuple).fetchall()
                elif cutoff > 0:
                    rows = src.execute("SELECT * FROM candles WHERE ts >= ?", (cutoff,)).fetchall()
                else:
                    rows = src.execute("SELECT * FROM candles").fetchall()
            else:
                if sym_tuple:
                    ph_s = ",".join("?" * len(sym_tuple))
                    rows = src.execute(f"SELECT * FROM cache_meta WHERE symbol IN ({ph_s})", sym_tuple).fetchall()
                else:
                    rows = src.execute("SELECT * FROM cache_meta").fetchall()
            if rows:
                ph = ",".join("?" * len(rows[0]))
                dst.executemany(f"INSERT OR REPLACE INTO {tbl} VALUES ({ph})", rows)
            counts[tbl] = len(rows)
        dst.commit()
        return counts["candles"], counts["cache_meta"]
    finally:
        src.close()
        dst.close()


def push_and_merge(
    tmp_db: Path,
    ssh_target: str,
    ssh_key: str,
    remote_db: str,
    remote_user: str,
) -> str:
    """gzip 压缩后经单条 SSH 管道上传，并在远端 SQLite WAL 模式在线原子合并（零停机）。"""
    gz_path = tmp_db.with_suffix(".db.gz")
    with tmp_db.open("rb") as f_in, gzip.open(gz_path, "wb", compresslevel=6) as f_out:
        shutil.copyfileobj(f_in, f_out)
    payload = gz_path.read_bytes()
    print(f"      Compressed payload: {len(payload) // 1024} KB", flush=True)

    remote_gz = f"/tmp/tj_public_candles_{os.getpid()}.db.gz"
    remote_tmp = f"/tmp/tj_public_candles_{os.getpid()}.db"
    ssh_opts = [
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=20",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=3",
    ]
    if ssh_key:
        ssh_opts += ["-i", os.path.expanduser(ssh_key)]

    remote_cmd = (
        f"set -euo pipefail; "
        f"trap 'rm -f {remote_gz} {remote_tmp}' EXIT; "
        f"cat > {remote_gz}; "
        f"gzip -df {remote_gz}; "
        f"chmod 644 {remote_tmp}; "
        f"sudo -u {remote_user} python3 -c \""
        f"import sqlite3; "
        f"dst=sqlite3.connect('{remote_db}', timeout=30.0); "
        f"dst.execute('PRAGMA busy_timeout=30000'); "
        f"dst.execute(\\\"ATTACH DATABASE '{remote_tmp}' AS src\\\"); "
        f"dst.execute('BEGIN IMMEDIATE'); "
        f"dst.execute('INSERT OR REPLACE INTO candles SELECT * FROM src.candles'); "
        f"dst.execute('INSERT OR REPLACE INTO cache_meta SELECT * FROM src.cache_meta'); "
        f"dst.commit(); "
        f"print('MERGED candles=%d series=%d latest=%s' % ("
        f"dst.execute('SELECT count(*) FROM candles').fetchone()[0], "
        f"dst.execute('SELECT count(*) FROM cache_meta').fetchone()[0], "
        f"dst.execute('SELECT max(fetched_at) FROM cache_meta').fetchone()[0])); "
        f"dst.close()\""
    )

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            res = subprocess.run(
                ["ssh", *ssh_opts, ssh_target, remote_cmd],
                input=payload,
                capture_output=True,
                check=True,
            )
            return res.stdout.decode("utf-8", errors="replace").strip()
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    raise last_exc or RuntimeError("ssh sync failed")


def notify_macos_new_signals() -> int:
    """扫描 6 大核心资产的新触发 4H/15m 长影线信号，并通过 macOS 原生右上角带声通知提醒（常开）。"""
    if platform.system() != "Darwin":
        return 0
    state_path = db.data_dir() / "notified_signals.json"
    try:
        seen = set(json.loads(state_path.read_text(encoding="utf-8"))[-300:]) if state_path.exists() else set()
    except Exception:
        seen = set()

    conn = db.connect()
    db.init_db(conn)
    fired = 0
    try:
        res = signals.scan_core_signals(conn, extended=False)
        for alert in res.get("alerts") or []:
            aid = alert.get("id")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            sound_name = "Hero" if alert.get("priority") == "sniper" else "Glass"
            title = str(alert.get("title") or "Trade Journal 信号").replace('"', "'")
            body = str(alert.get("body") or "").replace('"', "'")
            script = f'display notification "{body}" with title "Trade Journal" subtitle "{title}" sound name "{sound_name}"'
            subprocess.run(["osascript", "-e", script], check=False)
            fired += 1
        if fired:
            state_path.write_text(json.dumps(sorted(seen)[-300:], ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        conn.close()
    return fired


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync public OHLCV candles from local Mac to cloud Trade Journal.")
    parser.add_argument("--target", default=os.environ.get("SYNC_SSH_TARGET", ""), help="SSH target, e.g. ubuntu@1.2.3.4")
    parser.add_argument("--key", default=os.environ.get("SYNC_SSH_KEY", "~/.ssh/id_ed25519"), help="SSH private key path")
    parser.add_argument("--remote-db", default=os.environ.get("SYNC_REMOTE_DB", "/var/lib/trade-journal/journal.db"))
    parser.add_argument("--remote-user", default=os.environ.get("SYNC_REMOTE_USER", "tradejournal"))
    parser.add_argument("--intervals", default=os.environ.get("SYNC_INTERVALS", "4h,15m,5m,1d,1wk"))
    parser.add_argument("--recent-days", type=int, default=int(os.environ.get("SYNC_RECENT_DAYS", "30")), help="Only export candles within recent N days (0=full)")
    parser.add_argument("--core-only", action="store_true", help="Fast 5-min pulse: only refresh & sync the 6 core signal symbols")
    parser.add_argument("--skip-fetch", action="store_true", help="Only push existing local candles without re-fetching Yahoo")
    args = parser.parse_args()

    if not args.target:
        print("ERROR: 请提供 --target 或环境变量 SYNC_SSH_TARGET（如 ubuntu@1.2.3.4）", file=sys.stderr)
        return 2

    lock_path = db.data_dir() / "sync.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_f = lock_path.open("w")
    try:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("[skip] Another sync process is already running, skipping overlapping tick.", flush=True)
        lock_f.close()
        return 0

    try:
        t0 = time.time()
        intervals = [x.strip() for x in args.intervals.split(",") if x.strip()]
        sym_filter = list(signals.CORE_SIGNAL_SYMBOLS) if args.core_only else None
        recent_days = min(args.recent_days, 7) if args.core_only and args.recent_days > 0 else args.recent_days
        if not args.skip_fetch:
            if args.core_only:
                info = refresh_local_core(intervals, force=True)
            else:
                info = refresh_local_market(intervals, force=True)
            print(f"[1/3] Local Yahoo refresh done in {time.time() - t0:.1f}s: {info}", flush=True)
        else:
            print("[1/3] Skipped local fetch (--skip-fetch)", flush=True)

        src_db = db.default_db_path()
        with tempfile.TemporaryDirectory(prefix="tj-sync-") as td:
            tmp_db = Path(td) / "public_candles.db"
            c_cnt, m_cnt = export_public_candles(src_db, tmp_db, recent_days=recent_days, symbols_filter=sym_filter)
            print(f"[2/3] Exported public-only SQLite ({c_cnt} candles, {m_cnt} series, {tmp_db.stat().st_size // 1024} KB)", flush=True)
            out = push_and_merge(tmp_db, args.target, args.key, args.remote_db, args.remote_user)
            print(f"[3/3] Remote hot-merge done in {time.time() - t0:.1f}s: {out}", flush=True)
        fired = notify_macos_new_signals()
        if fired:
            print(f"[4/4] Fired {fired} macOS sound alert(s)", flush=True)
        return 0
    finally:
        try:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        lock_f.close()


if __name__ == "__main__":
    raise SystemExit(main())
