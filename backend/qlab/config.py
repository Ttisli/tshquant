"""全局配置。所有敏感项走环境变量，仓库里只放 .env.example。"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="QLAB_", extra="ignore")

    # 运行模式：paper=本地撮合，okx_demo=连 OKX 模拟盘，okx_live=实盘
    mode: str = "paper"
    data_dir: Path = Path("data")
    db_path: Path = Path("runtime/qlab.sqlite3")

    # 交易所
    okx_base_url: str = "https://www.okx.com"
    okx_api_key: str = ""
    okx_api_secret: str = ""
    okx_api_passphrase: str = ""
    okx_demo: bool = True
    okx_proxy: str = ""

    # 风控与仓位
    equity_usdt: float = 1000.0
    margin_per_trade: float = 150.0
    leverage: float = 5.0
    max_open_trades: int = 10
    fee_rate: float = 0.0005
    stoploss: float = 0.10

    # 策略参数
    timeframe: str = "5m"
    trend_ema: int = 200
    trailing_start: float = 0.04
    trailing_gap: float = 0.03
    # 止盈：按保证金算，三档时间（0/30/60 分钟）对应策略 minimal_roi
    take_profit_0: float = 0.04
    take_profit_30: float = 0.02
    take_profit_60: float = 0.01

    # 钉钉告警 / 实时面板（在网页「设置」里改，服务每轮重新读）
    alert_enabled: bool = True
    alert_to: str = "刘立伟"
    alert_user_id: str = "275163176921191116"
    alert_robot_code: str = "dinglhpmtzc8i8ocwc3n"
    alert_card_group: str = "cidnZKhl3E7xsygsHnAhfKZZQ=="
    alert_digest_min: int = 5
    alert_zero_hours: float = 24.0
    alert_text_digest: bool = False

    # 运行节奏
    poll_seconds: int = 20


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.db_path.parent.mkdir(parents=True, exist_ok=True)
    return s
