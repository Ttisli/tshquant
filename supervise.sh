#!/usr/bin/env bash
# qlab 守护：保证网关 + 网页服务在跑；如果机器人期望运行但进程没了，重新拉起来
set -u
cd /root/quant/qlab/backend
export QLAB_DATA_DIR=/root/quant/freqtrade/user_data/data/okx
export QLAB_OKX_PROXY=http://127.0.0.1:10808

# 0) 代理：xray 被停掉的话机器人就拉不到行情，顺手拉起来
if command -v systemctl > /dev/null 2>&1; then
  if ! systemctl is-active --quiet xray-proxy 2>/dev/null; then
    systemctl start xray-proxy 2>/dev/null
  fi
fi

# 0.5) Cloudflare 隧道（qlab.trissky.top 的入口）
if command -v systemctl > /dev/null 2>&1; then
  systemctl is-active --quiet qlab-tunnel || systemctl start qlab-tunnel 2>/dev/null
fi

# 1) 网关和网页交给 systemd 托管，这里只做兜底（systemd 不可用时才手动起）
if command -v systemctl > /dev/null 2>&1 && systemctl list-unit-files | grep -q qlab-web.service; then
  systemctl is-active --quiet qlab-gateway || systemctl start qlab-gateway 2>/dev/null
  systemctl is-active --quiet qlab-web     || systemctl start qlab-web 2>/dev/null
  systemctl is-active --quiet qlab-ws      || systemctl start qlab-ws 2>/dev/null
  systemctl is-active --quiet qlab-notify  || systemctl start qlab-notify 2>/dev/null
  systemctl is-active --quiet qlab-alert   || systemctl start qlab-alert 2>/dev/null
else
  if ! curl -s -m 2 http://127.0.0.1:8123/healthz > /dev/null 2>&1; then
    setsid nohup /usr/bin/python3 -m qlab.okx_gateway >> /root/quant/qlab_gateway.log 2>&1 &
  fi
  if ! curl -s -m 3 -o /dev/null http://127.0.0.1:8000/api/health; then
    setsid nohup /root/quant/qlab/run.sh >> /root/quant/qlab_server.log 2>&1 &
  fi
fi

# 3) 机器人：只有期望状态是 running 且进程不存在时才拉起
if [ -f runtime/bot_desired.json ]; then
  state=$(/usr/bin/python3 -c "import json;print(json.load(open('runtime/bot_desired.json')).get('state',''))" 2>/dev/null)
  if [ "$state" = "running" ] && ! pgrep -f "qlab.ft_runner trade --config $PWD/runtime/bot_config.json" > /dev/null 2>&1; then
    /usr/bin/python3 - <<'PY' >> /root/quant/qlab_supervise.log 2>&1
import json, sys
sys.path.insert(0, "/root/quant/qlab/backend")
from pathlib import Path
from qlab import ft_live
d = json.loads(Path("/root/quant/qlab/backend/runtime/bot_desired.json").read_text())
m = ft_live.BotManager()
if not m.running():
    keys = ft_live.load_keys({})
    risk = d.get("risk") or {}
    m.start(strategy=d["strategy"], strategy_path=Path("/root/quant/private_strategies"),
            pairs=d["pairs"], stake=float(d["stake"]), max_open=int(d["max_open"]),
            dry_run=bool(d["dry_run"]), keys=keys,
            stake_mode=d.get("stake_mode", "fixed"), stake_pct=float(d.get("stake_pct", 10)),
            stoploss=float(risk.get("stoploss", 0.05)),
            trailing=bool(risk.get("trailing", True)),
            trailing_start=float(risk.get("trailing_start", 0.04)),
            trailing_gap=float(risk.get("trailing_gap", 0.03)),
            tp0=float(risk.get("tp0", 0.04)), tp30=float(risk.get("tp30", 0.02)),
            tp60=float(risk.get("tp60", 0.01)))
    print("supervise: 机器人已重新拉起", d["strategy"])
PY
  fi
fi
