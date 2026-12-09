# QuantLab

自托管的量化研究与交易控制台：**回测和实盘用同一份 freqtrade 策略代码**，网页上选策略、跑回测、
看结果、开机器人。后端 FastAPI，前端 React + Vite，行情用本地 Feather，成交落 SQLite，
OKX 请求先过一个本地网关做限流和重试。

> 仓库里不含任何策略源码和交易所密钥：`private_strategies/`、`runtime/`、行情数据都在 `.gitignore` 里。

---

## 架构

```
                 ┌──────────────────── web (React + Vite) ─────────────────────┐
                 │  回测工作台 · 交易机器人 · 行情 · 数据 · 策略管理 · 日志 · 设置  │
                 └───────────────▲───────────────────────────▲───────────────────┘
                                 │ REST /api/*               │ WebSocket /ws
                 ┌───────────────┴───────────────────────────┴───────────────────┐
                 │                      FastAPI (qlab.api)                        │
                 │  认证 · 策略 · 回测队列 · 机器人控制 · 数据 · 币池筛选 · 日志     │
                 └───┬───────────────┬────────────────┬────────────────┬─────────┘
                     │               │                │                │
        ┌────────────▼──────┐ ┌──────▼─────────┐ ┌────▼─────────┐ ┌────▼──────────────┐
        │ BotManager        │ │ 回测队列        │ │ datasets     │ │ pairs screening    │
        │ qlab.ft_live      │ │ 单并发 + 暂停取消│ │ 增量合并落盘  │ │ 成交额/价差/深度    │
        └────────┬──────────┘ └──────┬─────────┘ └────┬─────────┘ └────┬──────────────┘
                 │                   │                │                │
        ┌────────▼───────────────────▼────────────────▼────────────────▼─────────┐
        │            freqtrade（策略解析、指标、撮合、风控；回测与实盘同引擎）        │
        │            backtesting ── 读本地 feather      trade ── 真实下单          │
        └────────────────────────────────┬────────────────────────────────────────┘
                                         │ HTTP（全部请求）
                              ┌──────────▼───────────┐        ┌──────────────────┐
                              │ 本地网关 okx_gateway  │───────▶│ OKX v5 REST API  │
                              │ 并发 4 / 重试 5 / 缓存 │        │ 模拟盘 or 实盘    │
                              └──────────────────────┘        └──────────────────┘
```

要点：

- **回测和实盘是同一份代码**：机器人就是 `freqtrade trade` 子进程，回测是 `freqtrade backtesting`，
  参数、指标、止损、移动止盈完全一致，不会出现「回测一套、实盘另一套」。
- **机器人独立于网页**：子进程脱离网页会话运行，网页重启不影响交易；网页重启后会自动接管已在跑的进程。
- **网关挡住并发高峰**：启动时几十个币要同时抓 K 线和 1h 辅助周期，网关把上游并发压到 4、失败重试 5 次、
  公共行情短缓存，实测把启动瞬间的拉取失败从十几次降到 0。
- **数据只增量补**：按缺口抓取、合并去重，绝不覆盖已有 K 线；中间断档也会被发现并补上。

## 主要能力

- **回测工作台**：顶部直接填开始/结束日期、本金、每笔保证金、最多持仓；左上角下拉切换策略；
  结果含收益概述、交易详情（开平仓精确到秒）、每日盈亏、日志输出、性能分析、策略源码、历史回测。
- **回测任务队列**：一次跑一个，后来的自动排队并显示位次；支持 **暂停 / 继续 / 取消**（真的对 freqtrade 进程发信号）；
  切页签、刷新都不丢任务；历史回测可回看并可用 **导出 Excel**（时间、买卖方向、盈亏、收益率）。
- **交易机器人**：任选策略（私有或自己上传/新建的）在 OKX 模拟盘实单运行，可勾「只本地试跑」；
  显示持仓浮盈、已平仓盈亏、胜率、账户可用；开平仓流水永久落盘（`runtime/bot_events.jsonl`），不受日志轮询影响。
- **币池筛选**：按 24h 成交额、买卖价差、前五档深度、本地数据覆盖、交易所可用性一键筛池并自动勾选。
- **数据管理**：按区间增量补 K 线，多币种后台任务推进；自动重建 1h/1d 辅助周期；上市前的空区间会明确提示。
- **策略管理**：上传、新建（生成可直接跑的 freqtrade 骨架）、在线编辑源码（保存前编译校验）。
- **日志与可观测**：环形缓冲 + WebSocket 推送、机器人日志分页、网关健康状态。
- **账号体系**：默认 `admin / 123456789`，PBKDF2 + HMAC token，全标准库；密钥在页面上打码回显。

## 目录

```
backend/qlab/
  api.py            FastAPI 路由（认证/策略/回测/机器人/数据/筛池/日志）
  ft_backend.py     回测编排：freqtrade backtesting、分批合并、暂停取消、结果解析
  ft_live.py        机器人编排：freqtrade trade 子进程、REST 读数、流水落盘、进程接管
  okx_gateway.py    本地网关：并发限流 / 重试 / 证书兜底 / 行情缓存
  datasets.py       本地 K 线：扫描、缺口计算、并发抓取、增量合并、派生周期重建
  data.py live.py   行情读取与实时 K 线
  auth.py config.py runtime_config.py logs.py storage.py models.py
web/               Vite + React + TypeScript + Recharts
private_strategies/ 私有策略（gitignore，不进仓库）
runtime/           用户库、机器人配置、交易流水、回测历史（gitignore）
```

## 快速开始

```bash
cp .env.example .env          # 需要时填 OKX 凭证与代理
make api                      # 后端 http://127.0.0.1:8000
make web                      # 前端 http://127.0.0.1:5173（代理到 8000）
make build                    # 构建前端产物到 web/dist，由后端直接托管
```

**回测与实盘依赖 freqtrade**，请先装好：

```bash
pip install freqtrade
echo $QLAB_FREQTRADE_BIN     # 默认 /usr/local/bin/freqtrade
```

`docker compose up --build` 可以起「API + 前端」做界面预览；容器内没有 freqtrade，
回测和机器人需要在宿主机上跑。

## 数据

- 目录：`user_data/data/okx/futures/`（freqtrade 约定，永续放 `futures/`，文件名带 `-futures`）
- 周期：`<PAIR>-5m-futures.feather` 为主，`1h` / `1d` 由 5m 重采样得到（起点落后或终点落后都会重建）
- 列：`date, open, high, low, close, volume`
- 补数据：只抓缺口（头、尾、中间断档），合并去重后原子写入；多缺口各用独立临时文件
- 交易所限制：OKX 5 分钟历史大约能追到 2023 年初，更早取不到；币种上市前的区间会提示「交易所没有数据」
- 实时哨兵：`qlab-ws` 用 WebSocket 订阅 18 个币的 `candle5m` / `candle1H`，收盘后 0.4 到 1.3 秒拿到已确认 K 线，
  落盘到 `runtime/ws_data/<PAIR>_<bar>.jsonl`；断线重连后按 `runtime/ws_state.json` 里的 `last_ts` 用 REST 补洞

## 交易机器人

| 项目 | 说明 |
|---|---|
| 运行方式 | `freqtrade trade` 子进程，交易所 OKX（模拟盘带 `x-simulated-trading` 头） |
| 策略 | 网页下拉选择，私有目录或本人上传目录，`can_short` 由策略决定 |
| 状态读取 | freqtrade REST（`127.0.0.1:8099`）+ 本地 sqlite，网页只做展示 |
| 启停 | 网页按钮；停止会写「停止标记」，服务重启不会把它自动拉起来 |
| 常驻 | 以独立 systemd 单元 `qlab-bot` 运行（`systemd-run`），重启网页服务不影响机器人；`runtime/bot_desired.json` 记录期望状态，守护脚本据此恢复 |
| 流水 | `qlab-notify` 每秒读一次成交（`/status` 拿持仓 + `/trades` 拿已平仓），新开仓/平仓 1 秒内落 `runtime/bot_events.jsonl` 和 `runtime/push_queue.jsonl`，网页与微信推送共用这份流水 |
| 币池 | 启动前按交易所实际合约过滤，模拟盘缺失的合约会直接剔除并记一行日志 |
| 行情时效 | `process_throttle_secs=2`，网关复用长连接 + 代理只走两个低延迟节点，收盘后 1 到 6 秒（中位 2 秒）拿到新 K 线 |

## 回测

- 统一走 freqtrade，多币种默认每批 6 个，避免内存打爆；结果合并时给出批次数与保守回撤
- 任务队列单并发，支持暂停（SIGSTOP）/ 继续（SIGCONT）/ 取消（SIGKILL），排队中也能取消
- 收益曲线由**逐笔已实现盈亏**累计（起点本金、终点期末权益），不会因分批时间轴对不齐而出现假跌
- 交易详情字段：开仓时间、平仓时间、交易对、方向、开仓价、平仓价、盈亏 U、盈亏 %、离场原因

## API 摘要

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/register` `/api/auth/login` `/api/auth/password` | 注册 / 登录 / 改密 |
| GET | `/api/health` | 存活探针（无需登录） |
| GET | `/api/status` | 机器人状态（策略、权益、可用、持仓） |
| GET/POST | `/api/bot` `/api/bot/start` `/api/bot/stop` `/api/bot/strategies` | 机器人状态、启停、可选策略 |
| GET | `/api/bot/log` `/api/bot/events` | 机器人日志分页、交易流水分页 |
| GET | `/api/strategies` | 私有 + 我的策略清单 |
| POST | `/api/strategies/new` | 新建策略（生成 freqtrade 骨架） |
| POST | `/api/strategies/upload` | 上传策略（仅存本人目录） |
| GET/PUT | `/api/strategies/{scope}/{name}/source` | 读写策略源码（保存前编译校验） |
| POST | `/api/backtest` | 同步回测（统一 freqtrade） |
| POST/GET | `/api/backtest/jobs[/{id}]` | 提交 / 查询回测任务（队列化） |
| POST | `/api/backtest/jobs/{id}/pause` `/resume` `/cancel` | 暂停 / 继续 / 取消 |
| GET | `/api/backtest/jobs/{id}/trades.xlsx` | 导出成交明细 Excel |
| GET | `/api/backtest/history[/{id}]` | 历史回测列表 / 明细 |
| GET | `/api/pairs` | 本地可回测的币种 |
| POST | `/api/pairs/screen` | 按流动性/盘口/本地数据筛币池 |
| GET | `/api/datasets` `/api/datasets/jobs[/{id}]` | 本地数据集清单 / 补数据任务 |
| POST | `/api/datasets/download` | 增量补 K 线 `{pairs,start,end,bar}` |
| GET | `/api/candles?source=live\|local` | K 线，live 直连 OKX，local 读本地 |
| GET | `/api/logs` `/api/config` | 服务日志 / 运行配置（密钥打码） |
| WS | `/ws?token=<token>` | 每 3 秒推送状态 + 最近日志 |

## 配置项

| 变量 | 默认 | 说明 |
|---|---|---|
| `QLAB_DATA_DIR` | `data` | 本地 K 线根目录（生产指向 freqtrade 的 `user_data/data/okx`） |
| `QLAB_FT_DATA` | `user_data/data/okx` | freqtrade 读取的数据目录 |
| `QLAB_FREQTRADE_BIN` | `/usr/local/bin/freqtrade` | freqtrade 可执行文件 |
| `QLAB_OKX_PROXY` | 空 | 出网代理，如 `http://127.0.0.1:10808` |
| `QLAB_OKX_GATEWAY_PORT` | `8123` | 本地网关端口 |
| `QLAB_OKX_GATEWAY_CONCURRENCY` | `4` | 网关上游并发 |
| `QLAB_OKX_GATEWAY_RETRIES` | `5` | 网关重试次数 |
| `QLAB_OKX_GATEWAY_TTL` | `3` | 公共行情缓存秒数 |
| `QLAB_MARGIN_PER_TRADE` / `QLAB_LEVERAGE` / `QLAB_MAX_OPEN_TRADES` | 150 / 5 / 10 | 默认载荷参数 |

## 运维

生产环境用四个 systemd 服务加一条 cron：

```ini
# /etc/systemd/system/qlab-gateway.service  → python3 -m qlab.okx_gateway   Restart=always
# /etc/systemd/system/qlab-web.service      → uvicorn qlab.api:app :8000    Restart=always
# /etc/systemd/system/qlab-ws.service       → python3 -m qlab.ws_sentinel     Restart=always
# /etc/systemd/system/qlab-notify.service   → python3 -m qlab.notify          Restart=always
*/2 * * * * /root/quant/qlab/supervise.sh    # 检查网关/网页/哨兵/推送/代理；机器人按期望状态恢复
```

- 机器人用 `systemd-run --unit=qlab-bot` 起成临时单元：策略和币池仍是网页上选，但不挂在网页进程的 cgroup 里，
  重启网页、重载后端都不会连带杀掉它；`supervise.sh` 读 `runtime/bot_desired.json`，
  只有期望状态是 `running` 且进程不存在时才拉起，点停止后不会违反意愿硬拉
- 日志：`qlab_server.log`（后端）、`qlab_gateway.log`（网关）、`qlab_ws.log`（哨兵）、
  `qlab_notify.log`（推送）、`runtime/bot.log`（机器人）
- 曾经踩过的坑：进程挂在桌面环境/会话下时，会话被重启会连带杀掉全部子进程（cgroup 级），
  所以网关和网页交给 systemd 托管，机器人交给 cron 守护

## 测试

```bash
cd backend && python -m pytest -q      # 4 passed
cd backend && ruff check .
cd web && npm run build
```

CI（`.github/workflows/ci.yml`）跑后端 pytest + ruff 和前端构建。

## 已知限制

- 分批回测每批独立本金再合并，**收益率会偏高**，看盈亏 U 和笔数更准；回撤取各批最大值，属保守估计
- 期货回测未接资金费率，空单的资金费成本没有计入
- OKX 模拟盘只开放约 195 个永续，实盘 559 个；部分币种只能在实盘交易
- 5 分钟历史深度受交易所限制（约 2023 年起）
- 微信推送要经过 agent，本机桥没有给外部进程的发送接口，所以成交事件 1 秒内发现、落盘，
  实际推到你手机的最快间隔是 1 分钟（定时任务取队列发送），不是秒级
- 延迟口径：信号按 5 分钟收盘算，收盘到下单 2 秒左右（哨兵 0.4 到 1.3 秒，freqtrade 那条路 1 到 6 秒）；
  本机到 OKX 全流量走代理，热连接单次往返 130 到 200ms，做不到毫秒级

## License

MIT
