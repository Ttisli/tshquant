#!/usr/bin/env bash
# qlab 后端启动脚本：数据目录直接用 freqtrade 的 okx 目录，补完 K 线就能回测
set -e
cd /root/quant/qlab/backend
export QLAB_DATA_DIR=/root/quant/freqtrade/user_data/data/okx
export QLAB_OKX_PROXY=http://127.0.0.1:10808

# OKX 本地网关（限流/重试/缓存）：没在跑就拉起来，机器人所有请求都走它
if ! curl -s -m 1 http://127.0.0.1:8123/healthz > /dev/null 2>&1; then
  setsid nohup /usr/bin/python3 -m qlab.okx_gateway >> /root/quant/qlab_gateway.log 2>&1 &
  sleep 1
fi

exec /usr/bin/python3 -m uvicorn qlab.api:app --host 0.0.0.0 --port 8000
