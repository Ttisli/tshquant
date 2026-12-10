import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { api, dataApi, type Dataset, type DownloadJob } from '../api'

const JOB_KEY = 'qlab_data_job'

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

export default function Data() {
  const [items, setItems] = useState<Dataset[]>([])
  const [pairs, setPairs] = useState<string[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [extra, setExtra] = useState('')
  const [start, setStart] = useState('2025-01-01')
  const [end, setEnd] = useState(today())
  const [bar, setBar] = useState('5m')
  const [job, setJob] = useState<DownloadJob | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState<Set<string>>(new Set())   // 展开了哪些合约
  const [barFilter, setBarFilter] = useState<'all' | '5m' | '1h' | '1d'>('all')
  const timer = useRef<number | null>(null)

  const load = () => dataApi.list().then(setItems).catch(() => undefined)

  useEffect(() => {
    load()
    api.pairs().then((r) => {
      const list = r.swap.length ? r.swap : r.default
      setPairs(list)
      setPicked(list)
    }).catch(() => undefined)
    // 先认本机记住的那个任务；它要是没了（后端重启会清空内存任务），就退回到服务端最新的任务
    const saved = localStorage.getItem(JOB_KEY)
    const adoptLatest = () =>
      dataApi.jobs().then((list) => {
        const running = (list as any[]).find((x) => x.status === 'running') || (list as any[])[0]
        if (running) { setJob(running as any); setBusy(running.status === 'running') }
      }).catch(() => undefined)
    if (saved) {
      dataApi.job(saved).then(setJob).catch(() => { localStorage.removeItem(JOB_KEY); adoptLatest() })
    } else { adoptLatest() }
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [])

  // 任务轮询：切页面、刷新都能接着看
  useEffect(() => {
    if (!job || job.status === 'done' || job.status === 'error') {
      if (timer.current) { window.clearInterval(timer.current); timer.current = null }
      return
    }
    if (timer.current) return
    timer.current = window.setInterval(() => {
      dataApi.job(job.id).then((j) => {
        setJob(j)
        if (j.status === 'done') { load(); setBusy(false) }
        if (j.status === 'error') setBusy(false)
      }).catch(() => {
        // 任务在后端已经不存在（服务重启或任务被清空）：别再冻在上一次的进度上
        dataApi.jobs().then((list) => {
          const running = (list as any[]).find((x) => x.status === 'running')
          if (running) { setJob(running as any); return }
          setJob(null); setBusy(false); localStorage.removeItem(JOB_KEY)
        }).catch(() => undefined)
      })
    }, 1500)
  }, [job])

  const toggle = (p: string) =>
    setPicked((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p]))

  const allPairs = useMemo(() => {
    const set = new Set([...pairs, ...picked])
    return Array.from(set).sort()
  }, [pairs, picked])

  async function submit() {
    const manual = extra.split(/[\s,，]+/).map((s) => s.trim()).filter(Boolean)
    const list = Array.from(new Set([...picked, ...manual]))
    if (!list.length) { setMsg('先选要补的币种'); return }
    setBusy(true)
    setMsg(null)
    try {
      const r = await dataApi.download({ pairs: list, start, end, bar })
      localStorage.setItem(JOB_KEY, r.job_id)
      const j = await dataApi.job(r.job_id)
      setJob(j)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
      setBusy(false)
    }
  }

  // 文件名 ADA_USDT_USDT-5m-futures.feather → 合约 ADA/USDT:USDT、周期 5m
  const groups = useMemo(() => {
    const map = new Map<string, { key: string; bars: Dataset[] }>()
    for (const d of items) {
      const [head, bar] = d.name.split('-')
      if (barFilter !== 'all' && bar !== barFilter) continue
      const parts = head.split('_')
      const contract = parts.length >= 3 ? `${parts[0]}/${parts[1]}:${parts[2]}` : head
      const g = map.get(contract) ?? { key: contract, bars: [] }
      g.bars.push(d)
      map.set(contract, g)
    }
    const order = { '5m': 0, '1h': 1, '1d': 2 } as Record<string, number>
    return [...map.values()]
      .map((g) => ({
        ...g,
        bars: [...g.bars].sort((a, b) =>
          (order[a.name.split('-')[1]] ?? 9) - (order[b.name.split('-')[1]] ?? 9)),
        rows: g.bars.reduce((a, d) => a + d.rows, 0),
        size: g.bars.reduce((a, d) => a + d.size_mb, 0),
        start: g.bars.map((d) => d.start).sort()[0],
        end: g.bars.map((d) => d.end).sort().slice(-1)[0],
      }))
      .sort((a, b) => a.key.localeCompare(b.key))
  }, [items, barFilter])

  const toggleGroup = (key: string) =>
    setOpen((cur) => {
      const next = new Set(cur)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })

  const allOpen = groups.length > 0 && groups.every((g) => open.has(g.key))
  const total = items.reduce((a, d) => a + d.rows, 0)
  const results = job?.results ?? []

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <h2>补 K 线 · 只补缺口，不覆盖原有数据</h2>
          <div className="jq-hint">{job?.status === 'running' ? '运行中' : ''}</div>
        </div>

        <div className="jq-params">
          <label>区间
            <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
            <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          </label>
          <label>周期
            <select value={bar} onChange={(e) => setBar(e.target.value)}>
              {['5m', '15m', '30m', '1h', '4h', '1d'].map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </label>
          <label>追加交易对
            <input value={extra} onChange={(e) => setExtra(e.target.value)}
              placeholder="如 ATOM/USDT:USDT，逗号分隔" style={{ width: '100%', maxWidth: 220 }} />
          </label>
          <button className="jqbtn primary" onClick={submit} disabled={busy}>
            {busy ? '下载中…' : '开始补数据'}
          </button>
          <span className="jq-hint">已选 {picked.length} 个</span>
          <button className="jqbtn" onClick={() => setPicked(pairs)}>全选</button>
          <button className="jqbtn" onClick={() => setPicked([])}>全不选</button>
        </div>

        <div className="pairgrid">
          {allPairs.map((p) => (
            <label className="pairitem" key={p}>
              <input type="checkbox" checked={picked.includes(p)} onChange={() => toggle(p)} />
              {p}
            </label>
          ))}
          {!allPairs.length && <span className="empty">还没有本地交易对，可在上方手动输入</span>}
        </div>

        {msg && <div className="toast">{msg}</div>}
        {job?.error && <div className="error">{job.error}</div>}
        {job && job.status !== 'error' && (
          <div className="jq-status" style={{ borderTop: '1px solid var(--border)', marginTop: 12 }}>
            <span>任务 {job.id}</span>
            <span className="jq-sep">|</span>
            <span>{job.status === 'done' ? '已完成' : job.progress || '排队中'}</span>
            <span className="jq-sep">|</span>
            <span>进度 {job.done_pairs}/{job.total_pairs}</span>
            <span className="jq-sep">|</span>
            <span>新增 K 线 {job.added.toLocaleString()} 根</span>
            {job.current && (
              <>
                <span className="jq-sep">|</span>
                <span>
                  {job.current} 已抓 {(job.current_rows ?? 0).toLocaleString()} 根
                  {(job as any).current_need
                    ? ` / 这对要补 ${Number((job as any).current_need).toLocaleString()} 根` : ''}
                </span>
              </>
            )}
            <span className="jq-sep">|</span>
            <span className="jq-hint">
              {(job as any).current_need && job.current_rows
                ? `本币进度 ${Math.min(100, Math.round((job.current_rows / Number((job as any).current_need)) * 100))}%`
                : ''}
            </span>
          </div>
        )}

        {results.length > 0 && (
          <table className="jq-table">
            <thead>
              <tr><th>币种</th><th>新增</th><th>合并后</th><th>区间</th><th>文件</th></tr>
            </thead>
            <tbody>
              {results.map((r) => (
                <tr key={r.pair}>
                  <td>{r.pair}</td>
                  <td className={r.added ? 'num-pos' : ''}>{(r.added ?? 0).toLocaleString()}</td>
                  <td>{(r.rows ?? 0).toLocaleString()}</td>
                  <td>{r.start ?? '-'} ~ {r.end ?? '-'}</td>
                  <td title={r.file}>{r.error ? `失败：${r.error}` : r.skipped ? r.note : (r.file ?? '').split('/').slice(-2).join('/')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>本地K线 · {groups.length} 个合约 / {total.toLocaleString()} 根</h2>
          <div className="row ds-tools">
            {(['all', '5m', '1h', '1d'] as const).map((b) => (
              <button key={b} className={`chipbtn ${barFilter === b ? 'on' : ''}`}
                onClick={() => setBarFilter(b)}>{b === 'all' ? '全部周期' : b}</button>
            ))}
            <button className="jqbtn small"
              onClick={() => setOpen(allOpen ? new Set() : new Set(groups.map((g) => g.key)))}>
              {allOpen ? '全部收起' : '全部展开'}
            </button>
            <button className="jqbtn" onClick={load}>刷新</button>
          </div>
        </div>
        <div className="ds-wrap">
        <table className="jq-table ds-table">
          <thead>
            <tr><th className="ds-exp"></th><th>合约</th><th>周期</th><th>根数</th><th>起</th><th>止</th><th>大小</th></tr>
          </thead>
          <tbody>
            {groups.map((g) => {
              const isOpen = open.has(g.key)
              return (
                <Fragment key={g.key}>
                  <tr className={`ds-group ${isOpen ? 'open' : ''}`}
                    onClick={() => toggleGroup(g.key)}>
                    <td className="ds-exp"><span className="ds-caret">{isOpen ? '▾' : '▸'}</span></td>
                    <td><b>{g.key}</b></td>
                    <td className="mono">{g.bars.length} 个周期</td>
                    <td className="mono">{g.rows.toLocaleString()}</td>
                    <td className="mono">{g.start}</td>
                    <td className="mono">{g.end}</td>
                    <td className="mono">{g.size.toFixed(2)} MB</td>
                  </tr>
                  {isOpen && g.bars.map((d) => (
                    <tr key={d.path} className="ds-child">
                      <td></td>
                      <td className="mute">{d.name}</td>
                      <td className="mono">{d.name.split('-')[1]}</td>
                      <td className="mono">{d.rows.toLocaleString()}</td>
                      <td className="mono">{d.start}</td>
                      <td className="mono">{d.end}</td>
                      <td className="mono">{d.size_mb} MB</td>
                    </tr>
                  ))}
                </Fragment>
              )
            })}
            {!groups.length && (
              <tr><td colSpan={7} className="empty">
                {items.length ? '这个周期下没有数据' : 'data/ 目录里还没有数据'}
              </td></tr>
            )}
          </tbody>
        </table>
        </div>
      </section>
    </>
  )
}
