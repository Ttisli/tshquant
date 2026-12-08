from pathlib import Path

import pytest

from qlab.auth import UserStore


def test_register_login_verify(tmp_path: Path):
    store = UserStore(tmp_path / "users.sqlite3", secret="test-secret")
    store.register("a@b.com", "secret123")
    token = store.login("a@b.com", "secret123")
    assert store.verify(token) == "a@b.com"


def test_duplicate_email_rejected(tmp_path: Path):
    store = UserStore(tmp_path / "users.sqlite3", secret="test-secret")
    store.register("a@b.com", "secret123")
    with pytest.raises(ValueError):
        store.register("a@b.com", "secret123")


def test_wrong_password_rejected(tmp_path: Path):
    store = UserStore(tmp_path / "users.sqlite3", secret="test-secret")
    store.register("a@b.com", "secret123")
    with pytest.raises(ValueError):
        store.login("a@b.com", "wrong")


def test_bad_token_rejected():
    from fastapi import HTTPException
    from qlab.auth import UserStore

    store = UserStore(Path("/tmp/qlab-t.sqlite3"), secret="s")
    with pytest.raises(HTTPException):
        store.verify("garbage.token")
