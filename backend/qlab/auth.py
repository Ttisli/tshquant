"""极简认证：PBKDF2 密码哈希 + HMAC 签名 token，全部标准库。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path

from fastapi import Depends, HTTPException, Request

SCHEMA = """
create table if not exists users (
  id integer primary key autoincrement,
  email text unique not null,
  password_hash text not null,
  created_at integer not null
);
"""


def _hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def _verify(password: str, stored: str) -> bool:
    try:
        salt_b64, digest_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expect = base64.b64decode(digest_b64)
        got = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
        return hmac.compare_digest(expect, got)
    except Exception:
        return False


class UserStore:
    def __init__(self, path: Path, secret: str):
        self.path = Path(path)
        self.secret = secret.encode()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.executescript(SCHEMA)

    def _conn(self):
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con

    def ensure(self, account: str, password: str) -> None:
        """默认账号：不存在才创建。"""
        with self._conn() as con:
            row = con.execute("select 1 from users where email=?", (account.lower(),)).fetchone()
        if not row:
            self.register(account, password)

    def register(self, email: str, password: str) -> dict:
        if len(password) < 6:
            raise ValueError("密码至少 6 位")
        if len(email.strip()) < 3:
            raise ValueError("账号至少 3 位")
        with self._conn() as con:
            try:
                con.execute("insert into users(email,password_hash,created_at) values(?,?,?)",
                            (email.lower(), _hash(password), int(time.time())))
            except sqlite3.IntegrityError:
                raise ValueError("邮箱已注册")
        return {"email": email.lower()}

    def login(self, email: str, password: str) -> str:
        with self._conn() as con:
            row = con.execute("select * from users where email=?", (email.lower(),)).fetchone()
        if not row or not _verify(password, row["password_hash"]):
            raise ValueError("邮箱或密码错误")
        return self._sign(email.lower())

    def change_password(self, account: str, old: str, new: str) -> None:
        if len(new) < 6:
            raise ValueError("新密码至少 6 位")
        with self._conn() as con:
            row = con.execute("select * from users where email=?", (account.lower(),)).fetchone()
        if not row or not _verify(old, row["password_hash"]):
            raise ValueError("原密码不正确")
        with self._conn() as con:
            con.execute("update users set password_hash=? where email=?", (_hash(new), account.lower()))

    def _sign(self, email: str) -> str:
        payload = base64.urlsafe_b64encode(
            json.dumps({"sub": email, "exp": int(time.time()) + 7 * 86400}).encode()
        ).decode().rstrip("=")
        sig = hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()[:32]
        return f"{payload}.{sig}"

    def verify(self, token: str) -> str:
        try:
            payload, sig = token.rsplit(".", 1)
            expect = hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()[:32]
            if not hmac.compare_digest(sig, expect):
                raise ValueError("bad signature")
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            if data["exp"] < time.time():
                raise ValueError("expired")
            return data["sub"]
        except Exception:
            raise HTTPException(status_code=401, detail="登录已失效")


def current_user(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="需要登录")
    store: UserStore = request.app.state.users
    return store.verify(header.split(" ", 1)[1])
