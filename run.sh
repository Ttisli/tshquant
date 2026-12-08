#!/usr/bin/env bash
# qlab 后端启动脚本：数据目录直接用 freqtrade 的 okx 目录，补完 K 线就能回测
set -e
cd /root/quant/qlab/backend
export QLAB_DATA_DIR=/root/quant/freqtrade/user_data/data/okx
export QLAB_OKX_PROXY=http://127.0.0.1:10808
exec /usr/bin/python3 -m uvicorn qlab.api:app --host 0.0.0.0 --port 8000
