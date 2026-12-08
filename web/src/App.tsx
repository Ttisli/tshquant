import { useEffect, useMemo, useState } from 'react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { BacktestResp, Status, Trade, getStatus, getTrades, runBacktest, startEngine, stopEngine } from './api'

const PAIRS = ['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT']

export default function App() {
  const [status, setStatus] = useState<Status | null>(null)
  const [trades, setTrades] = useState<Trade[]>([])
  const [bt, setBt] = useState<BacktestResp | null>(null)
  const [pair, setPair] = useState(PAIRS[0])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const tick = async () => {
      try {
        setStatus(await getStatus())
        setTrades(await getTrades())
      } catch (e) {
        setError(String(e))
      }
    }
    tick()
    const id = setInterval(tick, 5000)
    return () => clearInterval(id)
  }, [])

  const stats = useMemo(() => {
    const wins = trades.filter((t) => t.pnl > 0).length
    const pnl = trades.reduce((a, t) => a + t.pnl, 0)
    return { wins, pnl, total: trades.length }
  }, [trades])

  async function onBacktest() {
    setBusy(true)
    setError(null)
    try {
      setBt(await runBacktest({ pair, start: '2025-01-01', end: '2026-12-06', margin_per_trade: 150, leverage: 5 }))
    } catch (e) {
      setError(String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="app">
      <header>
        <h1>QuantLab</h1>
        <div className="pills">
          <span className={status?.running ? 'pill on' : 'pill'}>{status?.running ? '运行中' : '已停止'}</span>
          <span className="pill">{status?.mode ?? '-'}</span>
          <span className="pill">权益 {status ? status.equity.toFixed(2) : '-'} U</span>
        </div>
        <div className="actions">
          <button onClick={() => startEngine()}>启动引擎</button>
          <button className="ghost" onClick={() => stopEngine()}>停止</button>
        </div>
      </header>

      {error && <div className="error">{error}</div>}

      <section className="cards">
        <div className="card">
          <div className="label">持仓数</div>
          <div className="value">{status?.open_positions.length ?? 0}</div>
        </div>
        <div className="card">
          <div className="label">已平仓笔数</div>
          <div className="value">{stats.total}</div>
        </div>
        <div className="card">
          <div className="label">胜率</div>
          <div className="value">{stats.total ? ((stats.wins / stats.total) * 100).toFixed(1) : '0.0'}%</div>
        </div>
        <div className="card">
          <div className="label">累计盈亏</div>
          <div className={stats.pnl >= 0 ? 'value up' : 'value down'}>{stats.pnl.toFixed(2)} U</div>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>回测</h2>
          <div className="row">
            <select value={pair} onChange={(e) => setPair(e.target.value)}>
              {PAIRS.map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
            <button onClick={onBacktest} disabled={busy}>{busy ? '跑着…' : '跑 2025-2026'}</button>
          </div>
        </div>
        {bt && (
          <>
            <div className="stats-row">
              <span>笔数 {bt.summary.trades}</span>
              <span>收益 {bt.summary.net_pct}%</span>
              <span>回撤 {bt.summary.max_drawdown_pct}%</span>
              <span>胜率 {bt.summary.win_rate}%</span>
              <span>盈亏比 {bt.summary.profit_factor}</span>
            </div>
            <div className="chart">
              <ResponsiveContainer width="100%" height={260}>
                <AreaChart data={bt.equity}>
                  <defs>
                    <linearGradient id="eq" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#4ade80" stopOpacity={0.5} />
                      <stop offset="100%" stopColor="#4ade80" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#1f2937" />
                  <XAxis dataKey="date" hide />
                  <YAxis domain={['auto', 'auto']} stroke="#6b7280" width={60} />
                  <Tooltip contentStyle={{ background: '#0b1220', border: '1px solid #1f2937' }} />
                  <Area type="monotone" dataKey="equity" stroke="#4ade80" fill="url(#eq)" dot={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </>
        )}
      </section>

      <section className="panel">
        <h2>最近成交</h2>
        <table>
          <thead>
            <tr><th>交易对</th><th>方向</th><th>开仓价</th><th>平仓价</th><th>盈亏</th><th>原因</th></tr>
          </thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={i}>
                <td>{t.pair}</td>
                <td>{t.side}</td>
                <td>{t.entry_price.toFixed(2)}</td>
                <td>{t.exit_price.toFixed(2)}</td>
                <td className={t.pnl >= 0 ? 'up' : 'down'}>{t.pnl.toFixed(2)}</td>
                <td>{t.reason}</td>
              </tr>
            ))}
            {!trades.length && <tr><td colSpan={6} className="empty">还没有成交</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  )
}
