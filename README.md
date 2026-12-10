# QuantLab

自托管的量化研究与交易控制台：**回测和实盘用同一份 freqtrade 策略代码**，网页上选策略、跑回测、
看结果、开机器人。后端 FastAPI，前端 React + Vite，行情用本地 Feather，成交落 SQLite，
OKX 请求先过一个本地网关做限流和重试。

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
- **实时链路有独立哨兵**：`qlab-ws` 用 WebSocket 订阅，收盘后 0.4 到 1.3 秒拿到已确认 K 线；
  freqtrade 自己那条取数路径是 1 到 6 秒。两条并行，任一条卡住都不影响另一条。
- **成交流水独立于日志**：`qlab-notify` 每秒读一次成交，开平仓各写一条事件，网页与微信推送共用这份流水，
  不受日志轮转和轮询影响。

## 交易链路

从 K 线到持仓的一条主线，按发生顺序分七段；每段只有一个负责人，段与段之间只通过下面写明的接口衔接。

1. **行情**：`qlab-ws`（`ws_sentinel.py`）订阅 OKX 的 `candle5m` / `candle1H`，K 线一确认就落 `runtime/ws_data/`，同时写 `runtime/ws_state.json` 记延迟、缺口、服务端时间；断线重连后按 `last_ts` 用 REST 补洞。历史数据由网页的补数据任务调 `datasets.py` 增量抓、去重、原子合并成 Feather，`1h` / `1d` 由 5m 重采样。
2. **取数与指标**：机器人进程里的 freqtrade 经本地网关（`127.0.0.1:8123`）取 5m 与 1h 数据；策略在 `populate_indicators_1h` 用 1h 数据算头肩形态与颈线上沿、下沿，在 `populate_entry_trend` 算 5m EMA200 与入场条件。
3. **出信号**：每根 5m 收盘，freqtrade worker 调一次策略，`enter_long` / `enter_short` 由策略源码决定，freqtrade 自己不判断。
4. **下单**：信号成立的那一根，freqtrade 交易所层按市价单发给本地网关，网关限流、重试、公共行情走 3 秒缓存，再转发 OKX（模拟盘带 `x-simulated-trading`）。仓量、杠杆、最多持仓由 `ft_live` 写进 `runtime/bot_config.json` 后交给 freqtrade。
5. **持仓管理**：止损、时间止盈、移动止盈、出场信号全部由 freqtrade 执行引擎按策略属性处理，`ft_live` 不插手价格与风控。
6. **成交回流**：`ft_live` 从 freqtrade REST（`127.0.0.1:8099`）读 `/status` 和 `/trades`，成交落 `runtime/bot_trades.sqlite`；`qlab-notify` 每秒轮询一次，把新开仓、平仓写进 `runtime/bot_events.jsonl` 和 `runtime/push_queue.jsonl`。
7. **展示与通知**：网页通过 `/api/bot`、`/api/bot/events`、`/ws` 读上面这些数据，只做展示；微信推送由定时任务读 `push_queue.jsonl` 发出去。

控制面在交易链之外：`qlab.api` 负责鉴权和启停入口，真正拉起机器人是 `ft_live` 用 `systemd-run --unit=qlab-bot` 起一个脱离网页 cgroup 的单元；`supervise.sh` 每 2 分钟核对网关、网页、哨兵、推送、代理、隧道是否在跑，并按 `runtime/bot_desired.json` 恢复机器人，用户点过停止的不会被拉起。

## 成本与对齐

回测默认只算手续费，实盘还有资金费和滑点，所以结果里额外给出两项近似：

- **资金费**：按 OKX 历史资金费率（8 小时一结）对每笔持仓区间求和，空单方向相反；
  只在本地 `runtime/funding/` 缓存，6 小时过期。策略平均持仓 30 分钟，命中结算点的交易很少，这项通常接近 0。
- **滑点**：按名义价值每边 1bp 计（进出各一次），可调。

结果里 `costs.funding_fee`、`costs.slippage`、`costs.net_pct_after` 就是这两项和扣完之后的收益。

`POST /api/selfcheck` 做信号对齐：把同一时段回测的开仓点和实盘成交按 5m 对齐，
逐条给出「回测开、实盘没开」卡在哪个条件（形态 / 有效 / 穿越 / 对侧颈线 / EMA 方向），
五条全过却没开的归为配置差异（币池、预热窗口、代码版本）。判定用本地 feather 复算，
口径与策略一致（1h 只用已收盘那根、窗口 300、TA-Lib ATR），仍属近似，边界根可能差一根。

## 告警

`qlab-alert` 是独立服务，60 秒体检一次，出问题推钉钉；每 5 分钟把信号计算的结果推一条，
不盯屏幕也知道这一刻有没有触发。

| 类型 | 触发条件 | 静默期 |
|---|---|---|
| `bot_down` | 期望运行但 `qlab-bot` 单元不在 | 15 分钟 |
| `gateway_blocked` | 5 分钟内网关被挡（401/403/上游失败）≥ 10 次 | 30 分钟 |
| `ws_stale` | `ws_state.json` 超过 180 秒没更新或 `connected=false` | 30 分钟 |
| `rest_down` | freqtrade REST 不可达 | 20 分钟 |
| `zero_signal` | 距上次触发超过 24 小时 | 12 小时 |
| 实时面板 | 每 5 分钟刷新一张钉钉 AI 卡片（原地更新，不产生未读） | 固定节奏 |

推送用「量化投资信息机器人」这个应用机器人（`robotCode` + 用户 userId），消息显示成独立机器人，
机器人不可用时退回以本人身份私聊；都走本机已登录的 `dws` CLI，不额外保存 token；对象由 `QLAB_ALERT_TO`
指定，摘要间隔由 `QLAB_ALERT_DIGEST_MIN` 指定（0 关闭），连续零信号的阈值是
`QLAB_ALERT_ZERO_HOURS`。

实时面板是一张 A2UI 卡片（`qlab/templates/live_card.json`），发到 `QLAB_ALERT_CARD_GROUP`
指定的群，之后每 5 分钟用 `update-a2ui-card` 原地改数据，`bizId` 存在 `alert_state.json`，
重启后接着刷同一张；卡片失效会自动重建一张。状态落在 `runtime/alert_state.json`，重启不会重复轰炸。

## 模块职责

| 模块 | 负责 | 不负责 |
|---|---|---|
| `qlab/api.py` | 鉴权、策略读写、回测任务队列、机器人启停入口、补数据任务、币池筛选、日志与 WebSocket | 不算指标、不下单、不直接连交易所 |
| `qlab/ft_live.py` | 组装 config、起停 freqtrade 子进程、REST 读数、成交落盘、进程接管 | 不决定买卖点、不改风控参数 |
| `qlab/ft_backend.py` | 回测编排：分批、暂停取消、结果解析、指标与基准对比 | 不参与实盘 |
| 策略文件 | 1h 形态与颈线、5m 均线过滤、入场与出场条件、止损止盈属性 | 不管下单方式、不管仓位分配 |
| `qlab/okx_gateway.py` | 传输层：并发上限、重试、公共行情缓存、证书兜底、健康检查 | 不做业务判断 |
| `qlab/ws_sentinel.py` | 实时 K 线订阅、缺口检测与补齐、延迟统计 | 不下单、不维护历史库 |
| `qlab/datasets.py` | 历史 K 线增量抓取、去重合并、派生周期重建 | 不接触交易 |
| `qlab/notify.py` | 每秒读成交、写事件流水与推送队列 | 不改交易状态 |
| `qlab/runtime_config.py` | 网页可改的运行配置、密钥打码回显、落盘 | 不校验业务参数合法性 |
| web | 页面展示与操作入口 | 不做任何计算与决策 |
| `supervise.sh` + systemd | 进程守护与故障恢复 | 不碰策略与参数 |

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
  ft_runner.py      freqtrade 启动包装：命令行透传，只压掉白名单外的杠杆档位噪音
  okx_gateway.py    本地网关：并发限流 / 重试 / 证书兜底 / 行情缓存
  ws_sentinel.py    实时哨兵：WS 订阅 5m/1H、缺口检测与补齐、延迟统计
  datasets.py       本地 K 线：扫描、缺口计算、并发抓取、增量合并、派生周期重建
  notify.py         成交轮询：事件流水与推送队列
  runtime_config.py 网页可改的运行配置、密钥打码回显、落盘
  data.py live.py   行情读取与实时 K 线
  auth.py config.py logs.py
web/               Vite + React + TypeScript + Recharts
private_strategies/ 私有策略
runtime/           用户库、机器人配置、交易流水、回测历史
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
