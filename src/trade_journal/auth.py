"""管理员密码鉴权与公开只读围观模式：
- 未设置 TRADE_JOURNAL_ADMIN_PASSWORD（本机默认）：免登录全读写，零摩擦。
- 设置了 TRADE_JOURNAL_ADMIN_PASSWORD（线上部署）：访客默认只读围观，管理员输密码登录后写入与调用 AI。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time
from collections import defaultdict, deque
from typing import Deque

from fastapi import HTTPException, Request, Response

COOKIE_NAME = "tj_admin_session"
_LOGIN_WINDOW_SEC = 300
_MAX_LOGIN_ATTEMPTS = 10
_FAILED_LOGINS: dict[str, Deque[float]] = defaultdict(deque)


def get_admin_password() -> str:
    return (os.environ.get("TRADE_JOURNAL_ADMIN_PASSWORD") or "").strip()


def auth_enabled() -> bool:
    return bool(get_admin_password())


def _session_secret() -> bytes:
    explicit = (os.environ.get("TRADE_JOURNAL_SESSION_SECRET") or "").strip()
    if explicit:
        return explicit.encode("utf-8")
    # 未显式配置密钥时由管理员密码派生稳定签名密钥，重启服务后会话仍保持有效
    pwd = get_admin_password().encode("utf-8")
    return hashlib.sha256(b"trade-journal-session-v1:" + pwd).digest()


def _session_ttl_seconds() -> int:
    try:
        days = int((os.environ.get("TRADE_JOURNAL_SESSION_DAYS") or "30").strip())
    except ValueError:
        days = 30
    return max(1, min(365, days)) * 86400


def _use_secure_cookie(request: Request) -> bool:
    raw = (os.environ.get("TRADE_JOURNAL_SECURE_COOKIES") or "").strip().lower()
    if raw in ("1", "true", "yes"):
        return True
    if raw in ("0", "false", "no"):
        return False
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    return proto == "https"


def _sign(payload: str) -> str:
    sig = hmac.new(_session_secret(), payload.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")


def issue_session_token() -> tuple[str, int]:
    ttl = _session_ttl_seconds()
    exp = int(time.time()) + ttl
    payload = f"admin.{exp}"
    return f"{payload}.{_sign(payload)}", ttl


def verify_session_token(token: str) -> bool:
    if not auth_enabled() or not token:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != "admin":
        return False
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    if exp <= int(time.time()):
        return False
    expected = _sign(f"{parts[0]}.{parts[1]}")
    return hmac.compare_digest(parts[2], expected)


def is_admin_request(request: Request) -> bool:
    if not auth_enabled():
        return True
    token = request.cookies.get(COOKIE_NAME) or ""
    return verify_session_token(token)


def auth_state(request: Request) -> dict[str, bool]:
    enabled = auth_enabled()
    admin = is_admin_request(request)
    return {
        "authEnabled": enabled,
        "isAdmin": admin if enabled else True,
        "canEdit": admin,
    }


def require_admin(request: Request) -> None:
    if not is_admin_request(request):
        raise HTTPException(401, "当前为只读围观模式，仅管理员登录后可编辑或调用 AI")


def verify_and_login(request: Request, response: Response, password: str) -> dict[str, bool]:
    if not auth_enabled():
        return {"authEnabled": False, "isAdmin": True, "canEdit": True}

    client_ip = (
        (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    now = time.time()
    q = _FAILED_LOGINS[client_ip]
    while q and now - q[0] > _LOGIN_WINDOW_SEC:
        q.popleft()
    if len(q) >= _MAX_LOGIN_ATTEMPTS:
        raise HTTPException(429, "密码错误次数过多，请 5 分钟后再试")

    expected = get_admin_password()
    if not hmac.compare_digest((password or "").strip(), expected):
        q.append(now)
        raise HTTPException(401, "管理员密码不正确")

    q.clear()
    token, ttl = issue_session_token()
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=ttl,
        httponly=True,
        samesite="lax",
        secure=_use_secure_cookie(request),
        path="/",
    )
    return {"authEnabled": True, "isAdmin": True, "canEdit": True}


def logout(request: Request, response: Response) -> dict[str, bool]:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_use_secure_cookie(request),
    )
    enabled = auth_enabled()
    return {"authEnabled": enabled, "isAdmin": not enabled, "canEdit": not enabled}
