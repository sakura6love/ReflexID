"""轻量账号登录与服务端会话（角色：admin / courier）。

- 密码：PBKDF2-HMAC-SHA256 + 随机盐，标准库实现，不引入额外依赖；
- 会话：服务端 sessions 表 + HttpOnly Cookie（rx_session），可被服务端吊销；
- 初始账号由环境变量注入（ADMIN_USERNAME/ADMIN_PASSWORD、COURIER_USERNAME/COURIER_PASSWORD），
  绝不写入源码、日志或 Git；
- 鉴权依赖：get_current_user（任意登录）、require_admin（管理员）。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import Depends, HTTPException, Request

from . import db

PBKDF2_ITERATIONS = 200_000
SESSION_COOKIE = "rx_session"
DEFAULT_TTL_SECONDS = 8 * 3600


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_hex, hash_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, TypeError):
        return False


def session_ttl_seconds() -> int:
    try:
        return int(os.environ.get("SESSION_TTL_SECONDS", str(DEFAULT_TTL_SECONDS)))
    except ValueError:
        return DEFAULT_TTL_SECONDS


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "0") == "1"


def seed_default_users() -> None:
    """首次启动时按环境变量创建初始账号；已存在则不重复创建。不打印任何密码。"""
    admin_user = (os.environ.get("ADMIN_USERNAME") or "").strip()
    admin_pwd = os.environ.get("ADMIN_PASSWORD") or ""
    courier_user = (os.environ.get("COURIER_USERNAME") or "").strip()
    courier_pwd = os.environ.get("COURIER_PASSWORD") or ""
    with db.conn() as connection:
        if db.count_users(connection) == 0:
            if admin_user and admin_pwd:
                db.create_user(connection, admin_user, hash_password(admin_pwd), "admin")
            if courier_user and courier_pwd:
                db.create_user(connection, courier_user, hash_password(courier_pwd), "courier")


def _token_from_request(request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return token
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    return None


def get_current_user(request: Request) -> dict:
    token = _token_from_request(request)
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    with db.conn() as connection:
        session = db.get_session(connection, token)
        if not session:
            raise HTTPException(status_code=401, detail="会话无效")
        if int(session["expires_at"]) < int(time.time()):
            db.delete_session(connection, token)
            raise HTTPException(status_code=401, detail="会话已过期，请重新登录")
        user = db.get_user(connection, session["user_id"])
        if not user:
            raise HTTPException(status_code=401, detail="用户不存在")
    return {"id": user["id"], "username": user["username"], "role": user["role"]}


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def login(connection, username: str, password: str) -> dict | None:
    user = db.get_user_by_username(connection, username)
    if not user or not verify_password(password, user["password_hash"]):
        return None
    token = secrets.token_urlsafe(32)
    expires_at = int(time.time()) + session_ttl_seconds()
    db.create_session(connection, token, user["id"], user["role"], expires_at)
    return {
        "token": token,
        "expires_at": expires_at,
        "user": {"id": user["id"], "username": user["username"], "role": user["role"]},
    }


# ---- 登录失败限流（进程内；单 worker 有效）----
_LOGIN_LOCK = threading.Lock()
_LOGIN_FAILS: dict[str, tuple[int, float]] = {}


def _login_key(username: str, client_ip: str) -> str:
    return f"{username.strip().lower()}|{client_ip or '-'}"


def login_allowed(username: str, client_ip: str) -> tuple[bool, int]:
    """返回 (是否允许, 剩余锁定秒数)。"""
    now = time.time()
    with _LOGIN_LOCK:
        count, lock_until = _LOGIN_FAILS.get(_login_key(username, client_ip), (0, 0.0))
        if lock_until > now:
            return False, int(lock_until - now) + 1
        return True, 0


def record_login(username: str, client_ip: str, success: bool) -> None:
    now = time.time()
    key = _login_key(username, client_ip)
    try:
        max_fail = int(os.environ.get("REFLEXID_LOGIN_MAX_FAIL", "5"))
        lock_seconds = int(os.environ.get("REFLEXID_LOGIN_LOCK_SECONDS", "300"))
    except ValueError:
        max_fail, lock_seconds = 5, 300
    with _LOGIN_LOCK:
        if success:
            _LOGIN_FAILS.pop(key, None)
            return
        count, _ = _LOGIN_FAILS.get(key, (0, 0.0))
        count += 1
        if count >= max_fail:
            _LOGIN_FAILS[key] = (count, now + lock_seconds)
        else:
            _LOGIN_FAILS[key] = (count, 0.0)
