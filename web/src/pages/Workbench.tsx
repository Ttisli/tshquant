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
import { FtStrategy, api } from '../api'

type Job = { id: string; status: string; result?: any; error?: string; created: number; request?: any }
type Tab = 'overview' | 'trades' | 'log'

export default function Workbench() {
  const [strategies, setStrategies] = useState<FtStrategy[]>([])
  const [current, setCurrent] = useState<string>('')
  const [scope, setScope] = useState<'private' | 'mine'>('private')
  const [code, setCode] = useState('')
  const [dirty, setDirty] = useState(false)
  const [pairs, setPairs] = useState<string[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [start, setStart] = useState('2025-01-01')
  const [end, setEnd] = useState('2026-12-06')
  const [wallet, setWallet] = useState(1000)
  const [stake, setStake] = useState(150)
  const [maxOpen, setMaxOpen] = useState(10)
  const [job, setJob] = useState<Job | null>(null)
  const [tab, setTab] = useState<Tab>('overview')
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.strategies().then((r) => {
      const list = [...r.freqtrade.private, ...r.freqtrade.mine]
      setStrategies(list)
      if (list.length) setCurrent(list[0].class)
    }).catch(() => undefined)
    api.pairs().then((r) => {
      setPairs(r.swap)
      setSelected(r.swap)
    }).catch(() => undefined)
    const last = localStorage.getItem('qlab_last_job')
    if (last) {
      api.backtestJob(last).then((j) => {
        if (j.status === 'done') setJob(j as Job)
      }).catch(() => undefined)
    }
  }, [])

  useEffect(() => {
    if (!current) return
    const meta = strategies.find((s) => s.class === current)
    if (!meta) return
    const sc = meta.file && strategies.some((s) => s.class === current && s.file) ? scope : scope
    api.strategySource(sc, meta.file).then((r) => { setCode(r.content); setDirty(false) }).catch(() => undefined)
  }, [current, strategies])

  useEffect(() => {
    if (!job || job.status === 'done' || job.status === 'error') return
    const id = setInterval(async () => {
      try {
        const j = await api.backtestJob(job.id)
        setJob(j as Job)
        if (j.status === 'done') localStorage.setItem('qlab_last_job', job.id)
      } catch { /* ignore */ }
    }, 3000)
    return () => clearInterval(id)
  }, [job])

  const summary = job?.result?.summary
  const equity = job?.result?.equity ?? []
  const trades = job?.result?.trades ?? []

  const running = job?.status === 'queued' || job?.status === 'running'

  async function saveCode() {
    const meta = strategies.find((s) => s.class === current)
    if (!meta) return
    try {
      const r = await api.saveStrategySource(scope, meta.file, code)
      setDirty(false)
      setMsg(`已保存 ${meta.file}（${r.bytes} 字节）`)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  async function run() {
    setMsg(null)
    try {
      const j = await api.createBacktestJob({
        engine: 'freqtrade', strategy: current, scope,
        pairs: selected, start, end, stake, wallet, max_open: maxOpen,
      })
      localStorage.setItem('qlab_last_job', j.job_id)
      setJob({ id: j.job_id, status: 'queued', created: Date.now() / 1000 })
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  const pnlClass = useMemo(() => ((summary?.net_pct ?? 0) >= 0 ? 'up' : 'down'), [summary])

  return (
    <div className="wb">
      <aside className="wb-left">
        <div className="wb-head">策略</div>
        {strategies.map((s) => (
          <button
            key={s.file}
            className={current === s.class ? 'wb-item on' : 'wb-item'}
            onClick={() => setCurrent(s.class)}
          >
            <span>{s.class}</span>
            <small>{s.timeframe}</small>
          </button>
        ))}
        {!strategies.length && <div className="empty">还没有策略</div>}
      </aside>

      <section className="wb-center">
        <div className="wb-toolbar">
          <span className="muted">{current || '未选择'}</span>
          {dirty && <span className="pill">未保存</span>}
          <button className="ghost small" onClick={saveCode} disabled={!dirty}>保存源码</button>
          <button className="small" onClick={run} disabled={running || !selected.length || start >= end}>
            {running ? '回测中…' : '运行回测'}
          </button>
        </div>
        <textarea
          className="code wb-code"
          spellCheck={false}
          value={code}
          onChange={(e) => { setCode(e.target.value); setDirty(true) }}
          placeholder="选择左侧策略后可在此编辑源码"
        />
        <div className="wb-params">
          <label>开始 <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label>结束 <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
          <label>本金 <input className="num" type="number" value={wallet} onChange={(e) => setWallet(Number(e.target.value))} /></label>
          <label>每笔保证金 <input className="num" type="number" value={stake} onChange={(e) => setStake(Number(e.target.value))} /></label>
          <label>最大持仓 <input className="num" type="number" value={maxOpen} onChange={(e) => setMaxOpen(Number(e.target.value))} /></label>
          <span className="muted">币种 {selected.length}/{pairs.length}</span>
          <button className="ghost small" onClick={() => setSelected(pairs)}>全选</button>
          <button className="ghost small" onClick={() => setSelected([])}>清空</button>
        </div>
        <div className="pairgrid wb-pairs">
          {pairs.map((p) => (
            <label key={p} className="pairitem">
              <input type="checkbox" checked={selected.includes(p)}
                     onChange={(e) => setSelected(e.target.checked ? [...selected, p] : selected.filter((x) => x !== p))} />
              {p.replace(':USDT', '')}
            </label>
          ))}
        </div>
      </section>

      <section className="wb-right">
        <div className="wb-tabs">
          <button className={tab === 'overview' ? 'wbtab on' : 'wbtab'} onClick={() => setTab('overview')}>回测概览</button>
          <button className={tab === 'trades' ? 'wbtab on' : 'wbtab'} onClick={() => setTab('trades')}>交易明细</button>
          <button className={tab === 'log' ? 'wbtab on' : 'wbtab'} onClick={() => setTab('log')}>运行日志</button>
          <span className="muted" style={{ marginLeft: 'auto' }}>
            {job?.status === 'done' ? '已完成' : running ? '运行中…' : job?.status === 'error' ? '失败' : '未运行'}
          </span>
        </div>

        {msg && <div className="toast">{msg}</div>}
        {job?.status === 'error' && <div className="error">{job.error}</div>}

        {tab === 'overview' && (
          <>
            <div className="wb-metrics">
              <div><span>策略收益</span><b className={pnlClass}>{summary ? `${summary.net_pct}%` : '-'}</b></div>
              <div><span>最终权益</span><b>{summary ? `${summary.final_equity} U` : '-'}</b></div>
              <div><span>最大回撤</span><b>{summary ? `${summary.max_drawdown_pct}%` : '-'}</b></div>
              <div><span>胜率</span><b>{summary ? `${summary.win_rate}%` : '-'}</b></div>
              <div><span>盈亏比</span><b>{summary ? summary.profit_factor : '-'}</b></div>
              <div><span>交易笔数</span><b>{summary ? summary.trades : '-'}</b></div>
              <div><span>参与币种</span><b>{job?.result?.pairs_traded ?? '-'} / {job?.result?.pairs_tested ?? '-'}</b></div>
            </div>
            <div className="chart">
              <ResponsiveContainer width="100%" height={240}>
                <AreaChart data={equity}>
                  <defs>
                    <linearGradient id="wbEq" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#38bdf8" stopOpacity={0.45} />
                      <stop offset="100%" stopColor="#38bdf8" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#1e293b" />
                  <XAxis dataKey="date" hide />
                  <YAxis domain={['auto', 'auto']} stroke="#64748b" width={64} />
                  <Tooltip contentStyle={{ background: '#020617', border: '1px solid #1e293b' }} />
                  <Area type="monotone" dataKey="equity" stroke="#38bdf8" fill="url(#wbEq)" dot={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </>
        )}

        {tab === 'trades' && (
          <>
          {(job?.result?.by_pair && Object.keys(job.result.by_pair).length) ? (
            <table style={{ marginBottom: 12 }}>
              <thead><tr><th>币种</th><th>笔数</th><th>盈亏 U</th></tr></thead>
              <tbody>
                {Object.values(job.result.by_pair as Record<string, {pair: string; trades: number; pnl: number}>).map((v) => (
                  <tr key={v.pair}>
                    <td>{v.pair.replace(':USDT', '')}</td>
                    <td>{v.trades}</td>
                    <td className={v.pnl >= 0 ? 'up' : 'down'}>{v.pnl.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <table>
            <thead><tr><th>交易对</th><th>开仓</th><th>平仓</th><th>盈亏</th><th>原因</th></tr></thead>
            <tbody>
              {trades.map((t: any, i: number) => (
                <tr key={i}>
                  <td>{String(t.pair).replace(':USDT', '')}</td>
                  <td>{Number(t.entry_price).toFixed(2)}</td>
                  <td>{Number(t.exit_price).toFixed(2)}</td>
                  <td className={t.pnl >= 0 ? 'up' : 'down'}>{Number(t.pnl).toFixed(2)}</td>
                  <td>{t.reason}</td>
                </tr>
              ))}
              {!trades.length && <tr><td colSpan={5} className="empty">暂无成交</td></tr>}
            </tbody>
          </table>
          </>
        )}

        {tab === 'log' && (
          <pre className="wb-log">{job?.result?.log ?? '回测跑完后这里显示 freqtrade 输出'}</pre>
        )}
      </section>
    </div>
  )
}
