#!/usr/bin/env python3
"""从本地常开 Mac 刷新公开 OHLCV 行情，并安全热同步到云端 Trade Journal 服务器。

设计边界：
- 仅同步公开的 `candles` 与 `cache_meta` 两张行情表，绝不读取或上传任何个人复盘日记、盘前计划、铁律或教练对话。
- 远端通过 SQLite WAL 事务在线合并，无需重启 `trade-journal.service`，访客零中断。

用法：
  SYNC_SSH_TARGET=ubuntu@<server-ip> PYTHONPATH=src python3 scripts/sync_candles_to_server.py
"""
from __future__ import annotations

import argparse
import gzip
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from trade_journal import db, morning  # noqa: E402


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
            # 周线变化慢，仅在过期或显式要求时刷新；盘中周期每次强制刷新
            iv_force = force if iv != "1wk" else False
            morning.build_morning_charts(conn, interval=iv, force=iv_force)
        return {"vix": vix_price, "stocks": stock_cnt, "intervals": intervals}
    finally:
        conn.close()


def export_public_candles(src_db: Path, dst_db: Path) -> tuple[int, int]:
    """仅导出 candles 与 cache_meta 两张公开行情表。"""
    src = sqlite3.connect(str(src_db), timeout=30.0)
    dst = sqlite3.connect(str(dst_db))
    try:
        counts: dict[str, int] = {}
        for tbl in ("candles", "cache_meta"):
            row = src.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tbl,)).fetchone()
            if not row:
                raise RuntimeError(f"源数据库缺少表: {tbl}")
            dst.execute(row[0])
            rows = src.execute(f"SELECT * FROM {tbl}").fetchall()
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
    """gzip 压缩上传临时公开行情库，并在远端 SQLite WAL 模式在线原子合并（零停机）。"""
    gz_path = tmp_db.with_suffix(".db.gz")
    with tmp_db.open("rb") as f_in, gzip.open(gz_path, "wb", compresslevel=6) as f_out:
        shutil.copyfileobj(f_in, f_out)
    print(f"      Compressed payload: {gz_path.stat().st_size // 1024} KB", flush=True)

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

    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            subprocess.run(["scp", "-q", *ssh_opts, str(gz_path), f"{ssh_target}:{remote_gz}"], check=True)
            last_exc = None
            break
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    if last_exc is not None:
        raise last_exc

    merge_cmd = f"""
set -euo pipefail
trap 'rm -f "{remote_gz}" "{remote_tmp}"' EXIT
gzip -df "{remote_gz}"
chmod 644 "{remote_tmp}"
sudo -u {remote_user} python3 - <<'PY'
import sqlite3
dst = sqlite3.connect("{remote_db}", timeout=30.0)
dst.execute("PRAGMA busy_timeout=30000")
dst.execute("ATTACH DATABASE '{remote_tmp}' AS src")
dst.execute("BEGIN IMMEDIATE")
dst.execute("INSERT OR REPLACE INTO candles SELECT * FROM src.candles")
dst.execute("INSERT OR REPLACE INTO cache_meta SELECT * FROM src.cache_meta")
dst.commit()
c_cnt = dst.execute("SELECT count(*) FROM candles").fetchone()[0]
m_cnt = dst.execute("SELECT count(*) FROM cache_meta").fetchone()[0]
latest = dst.execute("SELECT max(fetched_at) FROM cache_meta").fetchone()[0]
dst.close()
print(f"MERGED candles={{c_cnt}} series={{m_cnt}} latest={{latest}}")
PY
"""
    res = None
    last_exc = None
    for attempt in range(3):
        try:
            res = subprocess.run(
                ["ssh", *ssh_opts, ssh_target, "bash -s"],
                input=merge_cmd,
                text=True,
                capture_output=True,
                check=True,
            )
            last_exc = None
            break
        except subprocess.CalledProcessError as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
    if last_exc is not None or res is None:
        raise last_exc or RuntimeError("ssh merge failed")
    return res.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync public OHLCV candles from local Mac to cloud Trade Journal.")
    parser.add_argument("--target", default=os.environ.get("SYNC_SSH_TARGET", ""), help="SSH target, e.g. ubuntu@1.2.3.4")
    parser.add_argument("--key", default=os.environ.get("SYNC_SSH_KEY", "~/.ssh/id_ed25519"), help="SSH private key path")
    parser.add_argument("--remote-db", default=os.environ.get("SYNC_REMOTE_DB", "/var/lib/trade-journal/journal.db"))
    parser.add_argument("--remote-user", default=os.environ.get("SYNC_REMOTE_USER", "tradejournal"))
    parser.add_argument("--intervals", default=os.environ.get("SYNC_INTERVALS", "4h,15m,1d,1wk"))
    parser.add_argument("--skip-fetch", action="store_true", help="Only push existing local candles without re-fetching Yahoo")
    args = parser.parse_args()

    if not args.target:
        print("ERROR: 请提供 --target 或环境变量 SYNC_SSH_TARGET（如 ubuntu@1.2.3.4）", file=sys.stderr)
        return 2

    t0 = time.time()
    intervals = [x.strip() for x in args.intervals.split(",") if x.strip()]
    if not args.skip_fetch:
        info = refresh_local_market(intervals, force=True)
        print(f"[1/3] Local Yahoo refresh done in {time.time() - t0:.1f}s: {info}", flush=True)
    else:
        print("[1/3] Skipped local fetch (--skip-fetch)", flush=True)

    src_db = db.default_db_path()
    with tempfile.TemporaryDirectory(prefix="tj-sync-") as td:
        tmp_db = Path(td) / "public_candles.db"
        c_cnt, m_cnt = export_public_candles(src_db, tmp_db)
        print(f"[2/3] Exported public-only SQLite ({c_cnt} candles, {m_cnt} series, {tmp_db.stat().st_size // 1024} KB)", flush=True)
        out = push_and_merge(tmp_db, args.target, args.key, args.remote_db, args.remote_user)
        print(f"[3/3] Remote hot-merge done in {time.time() - t0:.1f}s: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
