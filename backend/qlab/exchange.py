"""交易所适配：paper 本地撮合，okx_demo / okx_live 走 OKX REST。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import Settings


class ExchangeError(RuntimeError):
    pass


class OkxClient:
    """最小实现的 OKX v5 客户端，只覆盖下单/持仓/行情。"""

    def __init__(self, settings: Settings):
        self.s = settings
        self.base = settings.okx_base_url.rstrip("/")
        headers = {}
        if settings.okx_demo:
            headers["x-simulated-trading"] = "1"
        proxy = settings.okx_proxy or None
        self.client = httpx.Client(timeout=20, headers=headers, proxy=proxy)

    def _sign(self, ts: str, method: str, path: str, body: str) -> str:
        msg = f"{ts}{method.upper()}{path}{body}".encode()
        mac = hmac.new(self.s.okx_api_secret.encode(), msg, hashlib.sha256).digest()
        return base64.b64encode(mac).decode()

    def _request(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> Any:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        query = ""
        if params:
            query = "?" + "&".join(f"{k}={v}" for k, v in params.items())
        payload = json.dumps(body) if body else ""
        headers = {
            "OK-ACCESS-KEY": self.s.okx_api_key,
            "OK-ACCESS-SIGN": self._sign(ts, method, path + query, payload),
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self.s.okx_api_passphrase,
            "Content-Type": "application/json",
        }
        r = self.client.request(method, self.base + path + query, headers=headers, content=payload or None)
        data = r.json()
        if data.get("code") != "0":
            raise ExchangeError(f"{data.get('code')}: {data.get('msg')}")
        return data.get("data")

    def candles(self, inst_id: str, bar: str = "5m", limit: int = 300) -> list[list]:
        return self._request("GET", "/api/v5/market/candles", {"instId": inst_id, "bar": bar, "limit": limit})

    def set_leverage(self, inst_id: str, lever: float, pos_side: str = "long") -> Any:
        return self._request("POST", "/api/v5/account/set-leverage", body={
            "instId": inst_id, "lever": str(lever), "mgnMode": "isolated", "posSide": pos_side})

    def place_market(self, inst_id: str, side: str, size: float, reduce_only: bool = False) -> Any:
        body = {"instId": inst_id, "tdMode": "isolated", "side": side, "posSide": "long",
                "ordType": "market", "sz": str(size)}
        if reduce_only:
            body["reduceOnly"] = "true"
        return self._request("POST", "/api/v5/trade/order", body=body)

    def positions(self) -> Any:
        return self._request("GET", "/api/v5/account/positions", {"instType": "SWAP"})


class PaperBroker:
    """本地撮合，用于 paper 模式与测试。"""

    def __init__(self, settings: Settings):
        self.s = settings
        self.positions: dict[str, dict] = {}

    def set_leverage(self, *a, **k) -> None:
        return None

    def place_market(self, inst_id: str, side: str, size: float, reduce_only: bool = False, price: float = 0.0) -> dict:
        if side == "buy":
            self.positions[inst_id] = {"qty": size, "price": price}
        else:
            self.positions.pop(inst_id, None)
        return {"paper": True, "instId": inst_id, "side": side, "size": size}

    def positions(self) -> list[dict]:
        return [{"instId": k, "pos": v["qty"]} for k, v in self.positions.items()]
