import { useEffect, useMemo, useRef, useState } from 'react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from './api'
import { publishDone, publishJob } from './jobSync'

type Props = { scope: string; name: string; onClose: () => void; onSaved?: () => void; onOpenWorkbench?: () => void }

const DAY = 86400_000

function today(offset = 0) {
  const d = new Date(Date.now() - offset * DAY)
  return d.toLocaleDateString('sv-SE')
}

export default function StrategyStudio({ scope, name, onClose, onSaved, onOpenWorkbench }: Props) {
  const [code, setCode] = useState('')
  const [dirty, setDirty] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const [start, setStart] = useState('2025-01-01')
  const [end, setEnd] = useState(today())
  const [wallet, setWallet] = useState(1000)
  const [stake, setStake] = useState(150)
  const [maxOpen, setMaxOpen] = useState(10)
  const [busy, setBusy] = useState(false)
  const [jobId, setJobId] = useState('')
  const [job, setJob] = useState<any>(null)
  const [tab, setTab] = useState<'log' | 'err'>('log')

  const gutter = useRef<HTMLDivElement>(null)
  const area = useRef<HTMLTextAreaElement>(null)
  const jobTimer = useRef<number | null>(null)

  const lines = useMemo(() => code.split('\n').length, [code])

  useEffect(() => {
    api.strategySource(scope, name).then((r: any) => { setCode(r.content ?? ''); setDirty(false) })
      .catch((e: unknown) => setErr(String(e instanceof Error ? e.message : e)))
  }, [scope, name])

  useEffect(() => () => { if (jobTimer.current) window.clearInterval(jobTimer.current) }, [])

  async function save() {
    setSaving(true); setErr(null)
    try {
      await api.saveStrategySource(scope, name, code)
      setDirty(false); setMsg('已保存，回测会用最新代码')
      onSaved?.()
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally { setSaving(false) }
  }

  async function run() {
    if (dirty) await save()
    setBusy(true); setErr(null); setMsg(null); setJob(null)
    try {
      const list = await api.pairs()
      const universe = list.swap.length ? list.swap : list.default
      const req = {
        strategy: name.replace(/\.py$/, ''), scope, pairs: universe,
        start, end, wallet, stake, max_open: maxOpen,
      }
      const r = await api.createBacktestJob(req as any)
      setJobId(r.job_id)
      // 和回测工作台共享同一个任务：提交即同步
      const ref = {
        id: r.job_id, strategy: req.strategy, scope, created: Date.now(),
        params: { start, end, wallet, stake, maxOpen, pairs: universe },
        origin: 'strategy',
      }
      publishJob(ref)
      setMsg('回测已提交，回测工作台用的是同一个任务')
      if (jobTimer.current) window.clearInterval(jobTimer.current)
      jobTimer.current = window.setInterval(async () => {
        try {
          const j = await api.backtestJob(r.job_id)
          setJob(j)
          if (j.status !== 'running' && j.status !== 'queued') {
            window.clearInterval(jobTimer.current as number)
            jobTimer.current = null
            setBusy(false)
            publishDone(ref)
          }
        } catch { /* 忽略单次失败 */ }
      }, 2000)
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e)); setBusy(false)
    }
  }

  const result = job?.result ?? null
  const sum = result?.summary ?? null
  const m = result?.metrics ?? null

  const chartData = useMemo(() => {
    const eq = (result?.equity ?? []) as Array<{ date: string; equity: number }>
    const bm = (m?.benchmark ?? []) as Array<{ date: string; equity: number }>
    if (!eq.length) return []
    const toDay = (s: string) => String(s).slice(0, 10)
    const map = new Map<string, { day: string; equity?: number; bench?: number }>()
    eq.forEach((p) => { if (p.date) map.set(toDay(p.date), { day: toDay(p.date), equity: p.equity }) })
    bm.forEach((p) => {
      const k = toDay(p.date)
      const row = map.get(k) ?? { day: k }
      row.bench = p.equity
      map.set(k, row)
    })
    const rows = [...map.values()].sort((a, b) => a.day.localeCompare(b.day))
    let lastEq: number | undefined
    return rows.map((r) => {
      if (r.equity !== undefined) lastEq = r.equity
      return { ...r, equity: r.equity ?? lastEq }
    })
  }, [result, m])

  const pct = (v: any) => (v === null || v === undefined ? '--' : `${v}%`)
  const num = (v: any) => (v === null || v === undefined ? '--' : `${v}`)

  return (
    <section className="studio">
      <div className="studio-bar">
        <button className="jqbtn" onClick={onClose}>← 返回策略列表</button>
        <b>{name}</b>
        {dirty && <span className="pill">未保存</span>}
        <div className="spacer" />
        <button className="jqbtn" onClick={save} disabled={saving || !dirty}>{saving ? '保存中…' : '保存'}</button>
      </div>
      {msg && <div className="toast">{msg}</div>}
      {err && <div className="error">{err}</div>}

      <div className="studio-grid">
        <div className="studio-code">
          <div className="gutter" ref={gutter}>
            {Array.from({ length: lines }, (_, i) => <div key={i}>{i + 1}</div>)}
          </div>
          <textarea
            ref={area}
            value={code}
            spellCheck={false}
            onChange={(e) => { setCode(e.target.value); setDirty(true) }}
            onScroll={(e) => { if (gutter.current) gutter.current.scrollTop = (e.target as HTMLTextAreaElement).scrollTop }}
          />
        </div>

        <div className="studio-side">
          <div className="bt-params">
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            <span className="muted">至</span>
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
            <label>本金 <input className="num" type="number" value={wallet} onChange={(e) => setWallet(Number(e.target.value))} /></label>
            <label>每笔 <input className="num" type="number" value={stake} onChange={(e) => setStake(Number(e.target.value))} /></label>
            <label>最多持仓 <input className="num" type="number" value={maxOpen} onChange={(e) => setMaxOpen(Number(e.target.value))} /></label>
            <span className="chip">5 分钟</span>
            <div className="spacer" />
            <button className="jqbtn primary" onClick={run} disabled={busy}>{busy ? '回测中…' : '运行回测'}</button>
          </div>

          <div className="bt-metrics">
            {[
              ['策略收益', pct(sum?.net_pct)],
              ['基准收益', pct(m?.benchmark_return_pct)],
              ['Alpha', num(m?.alpha)],
              ['Beta', num(m?.beta)],
              ['Sharpe', num(m?.sharpe)],
              ['最大回撤', pct(sum?.max_drawdown_pct)],
            ].map(([k, v]) => (
              <div key={k} className="bt-metric"><span>{k}</span><b>{String(v)}</b></div>
            ))}
          </div>

          <div className="bt-chart">
            {chartData.length ? (
              <ResponsiveContainer width="100%" height={260}>
                <LineChart data={chartData}>
                  <CartesianGrid stroke="#f1f3f6" />
                  <XAxis dataKey="day" tick={{ fontSize: 10 }} stroke="#98a2b3" minTickGap={40} />
                  <YAxis tick={{ fontSize: 10 }} stroke="#98a2b3" width={58} domain={['auto', 'auto']} />
                  <Tooltip contentStyle={{ fontSize: 12 }} />
                  <Line type="monotone" dataKey="equity" name="策略" stroke="#1a6fe0" dot={false} strokeWidth={1.6} />
                  <Line type="monotone" dataKey="bench" name="基准 BTC" stroke="#e08a3c" dot={false} strokeWidth={1.3} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="empty">{busy ? '回测运行中…' : '设置参数后点运行回测'}</div>
            )}
          </div>

          <div className="bt-tabs">
            <button className={tab === 'log' ? 'on' : ''} onClick={() => setTab('log')}>日志</button>
            <button className={tab === 'err' ? 'on' : ''} onClick={() => setTab('err')}>结果 / 错误</button>
            {job?.status && (
              <span className="muted studio-task" style={{ marginLeft: 'auto' }}>
                任务 {job.status === 'queued' ? `排队中${job.queue_ahead ? `（前 ${job.queue_ahead} 个）` : ''}`
                  : job.status === 'running' ? '回测中'
                  : job.status === 'done' ? '已完成'
                  : job.status === 'canceled' ? '已取消'
                  : job.status === 'error' ? '失败' : job.status}
                {onOpenWorkbench && (
                  <button className="linkbtn" onClick={onOpenWorkbench}>在回测工作台查看</button>
                )}
              </span>
            )}
          </div>
          <pre className="bt-console">
            {tab === 'log'
              ? (job?.result?.log || job?.log || '还没有日志，跑一次回测就有了')
              : [job?.error, sum ? JSON.stringify(sum, null, 1) : ''].filter(Boolean).join('\n') || '暂无'}
          </pre>
        </div>
      </div>
    </section>
  )
}
