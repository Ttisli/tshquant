"""运行期配置：可在 Web 上改，落盘 runtime/config.json，敏感字段打码返回。"""
from __future__ import annotations

import json
from pathlib import Path

SECRET_KEYS = {"okx_api_key", "okx_api_secret", "okx_api_passphrase"}

EDITABLE = [
    "mode", "equity_usdt", "margin_per_trade", "leverage", "max_open_trades",
    "stoploss", "trailing_start", "trailing_gap",
    "take_profit_0", "take_profit_30", "take_profit_60",
    "trend_ema", "poll_seconds",
    "okx_demo", "okx_proxy", "okx_api_key", "okx_api_secret", "okx_api_passphrase",
    "alert_enabled", "alert_to", "alert_user_id", "alert_robot_code", "alert_card_group",
    "alert_digest_min", "alert_zero_hours", "alert_text_digest",
]


class RuntimeConfig:
    def __init__(self, path: Path, settings):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.settings = settings
        if self.path.exists():
            try:
                for k, v in json.loads(self.path.read_text()).items():
                    if hasattr(settings, k):
                        setattr(settings, k, v)
            except Exception:
                pass

    def snapshot(self) -> dict:
        data = {}
        for key in EDITABLE:
            value = getattr(self.settings, key, None)
            if key in SECRET_KEYS and value:
                data[key] = "******" + str(value)[-4:]
                data[f"{key}_set"] = True
            else:
                data[key] = value
        return data

    def save(self) -> None:
        disk = {key: getattr(self.settings, key, None) for key in EDITABLE}
        self.path.write_text(json.dumps(disk, ensure_ascii=False, indent=1))

    def update(self, values: dict) -> dict:
        saved = {}
        for key, value in values.items():
            if key not in EDITABLE or not hasattr(self.settings, key):
                continue
            if key in SECRET_KEYS and isinstance(value, str) and value.startswith("******"):
                continue  # 未修改的掩码值跳过
            setattr(self.settings, key, value)
            saved[key] = value
        self.save()
        return saved
