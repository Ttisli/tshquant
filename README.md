# QuantLab

轻量、可自托管的量化研究 / 回测 / 实盘框架。后端 FastAPI + 向量化回测，前端 React + Vite，
数据用 Parquet/Feather，成交落 SQLite，一条 `docker compose up` 就能跑起来。

> 默认只做**模拟盘 (paper)**，切换到 OKX 模拟盘或实盘需要自己填 API Key 并显式修改 `.env`。

---

## 特性

- **账号体系**：默认账号 `admin / 123456789`，支持用户名或邮箱登录，可继续注册新号（PBKDF2 + HMAC token，全标准库）
- **Web 终端**：总览 / 策略 / 行情 / 数据 / 回测 / 日志 / 设置 七个板块
- **行情查看**：任意币种的 5 分钟 K 线蜡烛图（SVG 自绘，带成交量），默认直连 OKX 实时，5 秒自动刷新，接口异常自动回落本地数据
- **数据管理**：列出本地所有数据集与覆盖区间，一键从 OKX 补数据落盘
- **在线配置**：运行模式、本金、保证金、杠杆、止损、移动止盈、OKX 密钥（打码回显）都能在网页改，保存即生效
- **日志看板**：内存环形缓冲 + WebSocket 实时推送到页面，支持按级别过滤
- **策略面板**：参数可在线修改并即时生效（杠杆、保证金、止损、移动止盈、趋势均线…）
- **策略即代码**：指标、形态、信号、风控都是纯函数，可直接单测，不依赖 GUI 或框架黑盒
- **内存友好**：币种多时自动分批回测（默认每批 6 个）并合并结果；K 线下载按 30 天分批流式写盘，不把整段历史堆进内存；同一时间只允许一个回测任务
- **回测引擎可切**：默认调用 **freqtrade** 作为回测后端（与实盘同引擎、数字可对齐），也可切到内置的轻量 qlab 引擎
- **策略私有 + 在线编辑**：私有策略放在 `private_strategies/`（已 gitignore），不进仓库；网页里可以直接打开源码编辑并保存（保存前编译校验），普通用户只能看/改自己上传的策略
- **同一套逻辑回测与实盘**：`Strategy -> Signal -> Broker`，回测与实盘走同一条信号通道
- **向量化回测**：固定保证金 + 杠杆 + 止损 + 移动止盈 + 双边手续费，逐 bar 撮合
- **Web 终端**：实时状态、权益曲线、成交列表、一键回测
- **可观测**：结构化日志、SQLite 账本、`/api/status` 心跳
- **安全默认**：密钥只走环境变量；模拟盘/实盘用不同 Key；仓库不含任何凭证

## 架构

```
         ┌────────────────────────── web (React + Vite) ─────────────────────────┐
         │  Dashboard   Backtest   Trades   Settings                             │
         └───────────────▲───────────────────────────▲───────────────────────────┘
                         │ REST /api/*               │ WebSocket /ws（状态推送）
         ┌───────────────┴───────────────────────────┴───────────────────────────┐
         │                            FastAPI (qlab.api)                          │
         │  /api/status  /api/engine/start|stop  /api/backtest  /api/trades        │
         └───────────────┬───────────────────────────┬───────────────────────────┘
                         │                           │
        ┌────────────────▼─────────────┐   ┌─────────▼─────────────┐
        │  Engine（异步轮询、信号调度） │   │  Backtester（离线）    │
        │  qlab.engine                │   │  qlab.backtest        │
        └──────┬───────────┬──────────┘   └─────────┬─────────────┘
               │           │                        │
      ┌────────▼──┐  ┌─────▼──────┐        ┌────────▼─────────┐
      │ Strategy  │  │  Broker     │        │ Indicators/Data  │
      │ 头肩底+   │  │ Paper / OKX │        │ EMA / 摆动 / FVG │
      │ 颈线+EMA  │  │ REST v5     │        │ Feather/Parquet  │
      └───────────┘  └────────────┘        └──────────────────┘
               │
      ┌────────▼─────────┐
      │ Storage (SQLite) │  trades / signals / equity
      └──────────────────┘
```

## 快速开始

### 本地

```bash
cp .env.example .env          # 填 OKX 凭证（先留空跑 paper）
make test                     # 3 个单测，秒级
make api                      # http://127.0.0.1:8000  文档 /docs
make web                      # http://127.0.0.1:5173  开发模式，代理到 8000
```

数据放到 `data/`，文件名形如 `BTC_USDT_USDT-5m.feather`（列：`date,open,high,low,close,volume`）。

### Docker

```bash
docker compose up --build     # http://127.0.0.1:8000 同时提供 API 和前端
```

## 策略（参考实现）

`qlab.strategy` 是一个可读、可测的头肩底突破策略，参数集中在 `Settings`：

1. **形态**：1 小时周期识别头肩底——左肩、头、右肩三个低点，头最低、两肩近似等高
2. **颈线**：两肩区间内最高点，形态确认后 `hold_bars` 根内有效
3. **入场**：5 分钟收盘价上穿颈线下沿（仍在颈线上方）且收盘价高于 EMA200
4. **出场**：上穿颈线上沿 / 触发止损 / 移动止盈回撤
5. **风控**：每笔固定保证金 `margin_per_trade`，杠杆 `leverage`，最多 `max_open_trades` 仓，双边手续费 `fee_rate`

> 这是**参考实现**，不是收益承诺。任何策略上线前请自己做样本外验证与资金曲线分析。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/register` `/api/auth/login` | 注册 / 登录，返回 token |
| GET | `/api/auth/me` | 当前用户 |
| GET | `/api/strategies` | 策略列表与可调参数 |
| PUT | `/api/strategies/{id}/params` | 在线修改策略参数 |
| POST | `/api/strategies/upload` | 上传自己的 freqtrade 策略（仅存本人目录） |
| GET/PUT | `/api/strategies/{scope}/{name}/source` | 在线读写策略源码（保存前做语法编译检查） |
| GET | `/api/logs` | 最近日志（配合 WS 实时流） |
| GET/PUT | `/api/config` | 读取 / 修改运行与桥接配置（密钥打码） |
| GET | `/api/candles?source=live\|local` | K 线数据，live 直连 OKX（默认），local 读本地 |
| GET | `/api/pairs` | 本地可回测的币种（区分永续/现货） |
| GET | `/api/datasets` | 本地数据集清单（根数、起止、大小） |
| POST | `/api/datasets/download` | 增量补 K 线：`{pairs,start,end,bar}`，只抓缺口并合并去重，绝不覆盖已有数据 |
| GET | `/api/datasets/jobs[/{id}]` | 补数据后台任务进度（多币种逐币推进） |
| GET | `/api/health` | 存活探针（无需登录） |
| GET | `/api/status` | 交易机器人状态（策略、权益、可用、持仓） |
| GET/POST | `/api/bot` `/api/bot/start` `/api/bot/stop` `/api/bot/strategies` | 交易机器人：任选策略在 OKX 模拟盘实单运行 |
| POST | `/api/strategies/new` | 新建策略（生成 freqtrade 骨架，可直接回测和实盘） |
| POST | `/api/backtest` | 同步回测，统一调用 freqtrade（与机器人同一份策略代码） |
| POST/GET | `/api/backtest/jobs[/{id}]` | 异步回测任务：提交后切页面/刷新都不丢，轮询取结果 |
| POST | `/api/auth/password` | 登录后修改密码（校验原密码） |
| WS | `/ws?token=<token>` | 每 3 秒推送状态 + 最近 40 条日志 |

## 配置项

| 变量 | 默认 | 说明 |
|---|---|---|
| `QLAB_MODE` | `okx_demo` | 交易统一走 freqtrade 机器人，这里是交易所环境 |
| `QLAB_EQUITY_USDT` | 1000 | 初始权益 |
| `QLAB_MARGIN_PER_TRADE` | 150 | 每笔保证金 |
| `QLAB_LEVERAGE` | 5 | 杠杆 |
| `QLAB_MAX_OPEN_TRADES` | 10 | 最大同时持仓 |
| `QLAB_STOPLOSS` | 0.05 | 价格止损 |
| `QLAB_TRAILING_START` / `GAP` | 0.04 / 0.03 | 移动止盈启动与回撤 |
| `QLAB_OKX_DEMO` | true | 是否用 OKX 模拟盘（请求头 `x-simulated-trading`） |
| `QLAB_OKX_PROXY` | 空 | 需要代理时填 `http://127.0.0.1:10808` |

## 测试与质量

```bash
cd backend && python -m pytest -q     # 7 passed
cd backend && ruff check .            # 静态检查
cd web && npm run build               # 前端产物
```

CI 在 `.github/workflows/ci.yml`：后端跑 pytest + ruff，前端跑构建。

## 目录

```
backend/qlab/     config / data / indicators / strategy / backtest / engine / exchange / storage / api
backend/tests/    pytest
web/              Vite + React + TypeScript + Recharts
data/             行情文件（.gitignore 掉）
runtime/          SQLite 账本（.gitignore 掉）
```

## 路线图

- [ ] 多策略并行与策略组合权重
- [ ] Walk-forward 与蒙特卡洛重采样内置化
- [ ] WebSocket 行情（摆脱 REST 轮询延迟）
- [ ] Postgres + Timescale 支持
- [ ] 告警通道（Telegram / 企业微信 / Server酱）

## 免责声明

本项目仅用于研究与教学，不构成投资建议。合约交易有爆仓风险，历史回测不代表未来收益。
作者不对任何交易损失负责。

## License

MIT
