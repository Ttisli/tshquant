import { useEffect, useState } from 'react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { BacktestResp, FtStrategy, api } from '../api'

export default function Backtest() {
  const [engine, setEngine] = useState<'freqtrade' | 'qlab'>('freqtrade')
  const [strategies, setStrategies] = useState<FtStrategy[]>([])
  const [strategy, setStrategy] = useState('')
  const [allPairs, setAllPairs] = useState<string[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [pair, setPair] = useState('BTC/USDT:USDT')
  const [stake, setStake] = useState(150)
  const [wallet, setWallet] = useState(1000)
  const [start, setStart] = useState('2025-01-01')
  const [end, setEnd] = useState('2026-12-06')
  const [margin, setMargin] = useState(150)
  const [leverage, setLeverage] = useState(5)
  const [bt, setBt] = useState<BacktestResp | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [status, setStatus] = useState<string>('idle')
  const [jobId, setJobId] = useState<string>(() => localStorage.getItem('qlab_bt_job') || '')

  useEffect(() => {
    api.pairs().then((r) => {
      setAllPairs(r.swap.length ? r.swap : r.default)
      setSelected(r.default)
      if (r.default.length) setPair(r.default[0])
    }).catch(() => undefined)
    api.strategies().then((r) => {
      const list = [...r.freqtrade.private, ...r.freqtrade.mine]
      setStrategies(list)
      if (list.length) setStrategy(list[0].class)
    }).catch(() => undefined)
  }, [])

  useEffect(() => {
    if (!jobId) return
    let stop = false
    const poll = async () => {
      try {
        const job = await api.backtestJob(jobId)
        if (stop) return
        setStatus(job.status)
        if (job.status === 'done') {
          setBt(job.result)
          localStorage.removeItem('qlab_bt_job')
          setJobId('')
        } else if (job.status === 'error') {
          setError(job.error ?? '回测失败')
          localStorage.removeItem('qlab_bt_job')
          setJobId('')
        }
      } catch { /* 任务过期 */ }
    }
    poll()
    const id = setInterval(poll, 3000)
    return () => { stop = true; clearInterval(id) }
  }, [jobId])

  async function run() {
    setBusy(true)
    setError(null)
    try {
      const body = engine === 'freqtrade'
        ? { engine, strategy, scope: 'private', pairs: selected, start, end, stake, wallet }
        : { engine, pair, start, end, margin_per_trade: margin, leverage }
      const job = await api.createBacktestJob(body)
      setStatus('queued')
      localStorage.setItem('qlab_bt_job', job.job_id)
      setJobId(job.job_id)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <h2>回测</h2>
          <div className="row">
            <span className="pill on">freqtrade 引擎</span>
            {engine === 'freqtrade' ? (
              <select value={strategy} onChange={(e) => setStrategy(e.target.value)}>
                {strategies.map((s) => <option key={s.class} value={s.class}>{s.class}</option>)}
              </select>
            ) : null}
            {engine === 'qlab' ? (
              <select value={pair} onChange={(e) => setPair(e.target.value)}>
                {allPairs.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            ) : null}
            {engine === 'freqtrade' ? (
              <>
                <input className="num" type="number" value={wallet} onChange={(e) => setWallet(Number(e.target.value))} title="回测本金" />
                <input className="num" type="number" value={stake} onChange={(e) => setStake(Number(e.target.value))} title="每笔保证金" />
              </>
            ) : (
              <>
                <input className="num" type="number" value={margin} onChange={(e) => setMargin(Number(e.target.value))} title="每笔保证金" />
                <input className="num" type="number" value={leverage} onChange={(e) => setLeverage(Number(e.target.value))} title="杠杆" />
              </>
            )}
            <button onClick={run} disabled={busy || !selected.length || start >= end || status === 'running' || status === 'queued'}>
              {status === 'running' || status === 'queued' ? '后台回测中…' : '开始回测'}
            </button>
          </div>
        </div>
        <div className="row" style={{ marginBottom: 10 }}>
          <span className="muted">时间区间</span>
          <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          <span className="muted">→</span>
          <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          <button className="ghost small" onClick={() => { setStart('2025-01-01'); setEnd('2025-12-31') }}>2025全年</button>
          <button className="ghost small" onClick={() => { setStart('2026-01-01'); setEnd('2026-12-06') }}>2026全年</button>
          <button className="ghost small" onClick={() => { setStart('2025-01-01'); setEnd('2026-12-06') }}>两年</button>
          <button className="ghost small" onClick={() => { setStart('2025-10-01'); setEnd('2026-03-31') }}>近半年</button>
        </div>
        {engine === 'freqtrade' && (
          <div className="pairbox">
            <div className="row" style={{ marginBottom: 8 }}>
              <span className="muted">回测币种（已选 {selected.length}/{allPairs.length}）</span>
              <button className="ghost small" onClick={() => setSelected(allPairs)}>全选</button>
              <button className="ghost small" onClick={() => setSelected([])}>清空</button>
            </div>
            <div className="pairgrid">
              {allPairs.map((p) => (
                <label key={p} className="pairitem">
                  <input
                    type="checkbox"
                    checked={selected.includes(p)}
                    onChange={(e) =>
                      setSelected(e.target.checked ? [...selected, p] : selected.filter((x) => x !== p))
                    }
                  />
                  {p.replace(':USDT', '')}
                </label>
              ))}
            </div>
          </div>
        )}
        {error && <div className="error">{error}</div>}
        {(status === 'queued' || status === 'running') && (
          <div className="toast">回测在服务器后台跑，可以切到别的板块甚至刷新页面，回来看结果还在。</div>
        )}
        {bt && (
          <>
            <div className="stats-row">
              <span>笔数 <b>{bt.summary.trades}</b></span>
              <span>收益 <b className={bt.summary.net_pct >= 0 ? 'up' : 'down'}>{bt.summary.net_pct}%</b></span>
              <span>回撤 <b>{bt.summary.max_drawdown_pct}%</b></span>
              <span>胜率 <b>{bt.summary.win_rate}%</b></span>
              <span>盈亏比 <b>{Number.isFinite(bt.summary.profit_factor) ? bt.summary.profit_factor : '∞'}</b></span>
            </div>
            <div className="chart">
              <ResponsiveContainer width="100%" height={280}>
                <AreaChart data={bt.equity}>
                  <defs>
                    <linearGradient id="eq" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#38bdf8" stopOpacity={0.45} />
                      <stop offset="100%" stopColor="#38bdf8" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#1e293b" />
                  <XAxis dataKey="date" hide />
                  <YAxis domain={['auto', 'auto']} stroke="#64748b" width={64} />
                  <Tooltip contentStyle={{ background: '#020617', border: '1px solid #1e293b' }} />
                  <Area type="monotone" dataKey="equity" stroke="#38bdf8" fill="url(#eq)" dot={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </>
        )}
      </section>
    </>
  )
}
