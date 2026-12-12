import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { FtStrategy, HistoryItem, api, request } from '../api'
import { JobRef, lastJobId, publishJob, subscribeJob } from '../jobSync'

type Job = { id: string; status: string; paused?: boolean; queue_ahead?: number; result?: any; error?: string; created: number }
const NAV: Array<[Section, string]> = [
  ['overview', '收益概述'],
  ['trades', '交易详情'],
  ['daily', '每日持仓&收益'],
  ['log', '日志输出'],
  ['perf', '性能分析'],
  ['code', '策略代码'],
  ['history', '历史回测'],
]

type Section = 'overview' | 'trades' | 'daily' | 'log' | 'perf' | 'code' | 'history'
type Tab = 'edit' | 'detail'

export default function Workbench() {
  const [strategies, setStrategies] = useState<FtStrategy[]>([])
  const [privateList, setPrivateList] = useState<FtStrategy[]>([])
  const [mineList, setMineList] = useState<FtStrategy[]>([])
  const [current, setCurrent] = useState('')          // 策略类名（用于回测请求）
  const [scope, setScope] = useState<'private' | 'mine'>('private')
  const [pick, setPick] = useState('')                // 唯一键 scope|文件名
  const [code, setCode] = useState('')
  const [dirty, setDirty] = useState(false)
  const [pairs, setPairs] = useState<string[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const savedParams = (() => {
    try { return JSON.parse(localStorage.getItem('qlab_bt_params') || '{}') } catch { return {} }
  })()
  const [start, setStart] = useState<string>(savedParams.start ?? '2025-01-01')
  const [end, setEnd] = useState<string>(savedParams.end ?? (() => { const d = new Date(); const p = (n: number) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}` })())
  const [wallet, setWallet] = useState<number>(savedParams.wallet ?? 1000)
  const [stake, setStake] = useState<number>(savedParams.stake ?? 150)
  const [maxOpen, setMaxOpen] = useState(10)
  const [stoploss, setStoploss] = useState(10)     // 保证金百分比
  const [stakeMode, setStakeMode] = useState<'fixed' | 'percent'>('fixed')
  const [stakePct, setStakePct] = useState(10)
  const [tp0, setTp0] = useState(4)
  const [tp30, setTp30] = useState(2)
  const [tp60, setTp60] = useState(1)
  const [job, setJob] = useState<Job | null>(null)
  const [adopted, setAdopted] = useState<any>(null)   // 从别处同步过来的任务参数
  const [section, setSection] = useState<Section>('overview')
  const [tab, setTab] = useState<Tab>('detail')
  const [msg, setMsg] = useState<string | null>(null)
  const [history, setHistory] = useState<HistoryItem[]>([])
  const [groupDay, setGroupDay] = useState(false)
  const [picked, setPicked] = useState<string[]>([])
  const [showPairs, setShowPairs] = useState(false)
  const [liveLog, setLiveLog] = useState<string[]>([])
  const [liveProg, setLiveProg] = useState<{ pct: number; done: number; total: number } | null>(null)
  const [liveBatch, setLiveBatch] = useState<{ done: number; total: number } | null>(null)
  const [memPct, setMemPct] = useState<number | null>(null)
  const [tradeLimit, setTradeLimit] = useState(120)   // 手机上一次性渲染几千行会卡
  const [histLog, setHistLog] = useState<string | null>(null)
  const [elapsed, setElapsed] = useState<number>(0)
  const [eta, setEta] = useState<number | null>(null)
  const pickNow = useRef('')

  useEffect(() => {
    api.strategies().then((r) => {
      setPrivateList(r.freqtrade.private)
      setMineList(r.freqtrade.mine)
      const list = [...r.freqtrade.private, ...r.freqtrade.mine]
      setStrategies(list)
      const remembered = localStorage.getItem('qlab_bt_strategy')
      type Scoped = FtStrategy & { scope: 'private' | 'mine' }
      const all: Scoped[] = [
        ...r.freqtrade.private.map((x): Scoped => ({ ...x, scope: 'private' })),
        ...r.freqtrade.mine.map((x): Scoped => ({ ...x, scope: 'mine' })),
      ]
      const found = all.find((x) => `${x.scope}|${x.file}` === remembered) ?? all[0] ?? null
      if (found) {
        setPick(`${found.scope}|${found.file}`)
        setScope(found.scope); setCurrent(found.class)
      } else if (list.length) setCurrent(list[0].class)
    }).catch(() => undefined)
    api.pairs().then((r) => { setPairs(r.swap); setSelected(r.swap) }).catch(() => undefined)
    request<any>('/api/config').then((c) => {
      if (typeof c.stoploss === 'number') setStoploss(Math.round(c.stoploss * 1000) / 10)
      if (typeof c.take_profit_0 === 'number') setTp0(Math.round(c.take_profit_0 * 1000) / 10)
      if (typeof c.take_profit_30 === 'number') setTp30(Math.round(c.take_profit_30 * 1000) / 10)
      if (typeof c.take_profit_60 === 'number') setTp60(Math.round(c.take_profit_60 * 1000) / 10)
    }).catch(() => undefined)
    adoptJob()
    api.backtestHistory().then(setHistory).catch(() => undefined)
  }, [])

  // 接住后端最新任务：正在跑/排队的优先，其次上次那个，再其次最近一次
  // 任务池是内存的，后端重启会清空，这时退回历史里最近一条，保证页面不会空着
  async function adoptJob(id?: string) {
    const wanted = id ?? lastJobId()
    try {
      const list = await api.backtestJobs()
      const active = list.find((j) => j.status === 'running' || j.status === 'queued')
      const target = active ?? (wanted ? list.find((j) => j.id === wanted) : undefined) ?? list[0]
      if (target) { setJob(target as Job); setAdopted(target.request ?? null); return }
    } catch { /* 列表取不到就按 id 单个取 */ }
    try {
      if (wanted) { setJob((await api.backtestJob(wanted)) as Job); return }
    } catch { /* 继续退回历史 */ }
    try {
      const hist = await api.backtestHistory()
      setHistory(hist)
      const last = (wanted && hist.find((h) => h.id === wanted)) || hist[0]
      if (!last) return
      const full = await api.historyItem(last.id)
      setJob({ id: last.id, status: 'done', result: full, created: Number(last.finished ?? 0) })
      setAdopted({ strategy: last.strategy, scope: last.scope, pairs: last.pairs,
        start: last.start, end: last.end, wallet: last.wallet, stake: last.stake, max_open: last.max_open })
    } catch { /* 历史也没有就保持空白 */ }
  }

  // 策略管理那边点了运行回测 → 这里立刻切到同一个任务
  useEffect(() => {
    return subscribeJob((msg) => {
      if (msg.type === 'job') {
        setSection('overview'); setTab('detail')
        setJob({ id: msg.ref.id, status: 'queued', created: Date.now() / 1000 })
        setMsg(`策略管理提交了回测：${msg.ref.strategy ?? ''}`)
        api.backtestJob(msg.ref.id).then((j) => {
          setJob(j as Job)
          setAdopted((j as any).request ?? null)
        }).catch(() => undefined)
      } else {
        api.backtestHistory().then(setHistory).catch(() => undefined)
      }
    })
  }, [])

  // 从别的标签页切回来时对齐一次
  useEffect(() => {
    const onShow = () => {
      if (document.visibilityState === 'visible') {
        adoptJob()
        api.backtestHistory().then(setHistory).catch(() => undefined)
      }
    }
    document.addEventListener('visibilitychange', onShow)
    window.addEventListener('focus', onShow)
    return () => {
      document.removeEventListener('visibilitychange', onShow)
      window.removeEventListener('focus', onShow)
    }
  }, [])

  useEffect(() => {
    pickNow.current = pick
  }, [pick])

  useEffect(() => {
    if (!pick) return
    const [pScope, pFile] = pick.split('|')
    if (!pScope || !pFile) return
    // 同步任务会中途换策略，晚到的响应不能盖掉新选的那份
    api.strategySource(pScope, pFile)
      .then((r) => {
        if (pickNow.current !== pick) return
        setCode(r.content); setDirty(false)
      })
      .catch((e) => {
        if (pickNow.current !== pick) return
        setCode(''); setMsg(String(e instanceof Error ? e.message : e))
      })
  }, [pick])

  useEffect(() => {
    if (pick) localStorage.setItem('qlab_bt_strategy', pick)
  }, [pick])

  useEffect(() => {
    localStorage.setItem('qlab_bt_params', JSON.stringify({ start, end, wallet, stake, maxOpen, pairs: selected }))
  }, [start, end, wallet, stake, maxOpen, selected])

  // 运行中实时拉日志：进度条 + 尾行，边跑边看
  useEffect(() => {
    if (!job?.id) return
    const running = job.status === 'running' || job.status === 'queued'
    if (!running) return
    let stop = false
    const pull = async () => {
      try {
        const r = await api.backtestLog(job.id, 120)
        if (stop) return
        setLiveLog((r.lines as string[]) ?? [])
        setLiveProg(r.progress ?? null)
        setLiveBatch(r.batch ?? null)
        setMemPct(typeof r.memory_pct === 'number' ? r.memory_pct : null)
        setElapsed(Number(r.elapsed_s ?? 0))
        setEta(r.eta_s == null ? null : Number(r.eta_s))
      } catch { /* 忽略单次失败 */ }
    }
    pull()
    const id = window.setInterval(pull, 2000)
    return () => { stop = true; window.clearInterval(id) }
  }, [job?.id, job?.status])

  useEffect(() => {
    if (!job || ['done', 'error', 'canceled'].includes(job.status)) return
    const id = setInterval(async () => {
      try {
        const j = await api.backtestJob(job.id)
        setJob(j as Job)
        if (['done', 'error', 'canceled'].includes(j.status)) {
          api.backtestHistory().then(setHistory).catch(() => undefined)
        }
      } catch { /* ignore */ }
    }, 2500)
    return () => clearInterval(id)
  }, [job])

  // 同步过来的任务：参数和策略选择一起对齐，避免出现「跑的是 A、选择框显示 B」
  useEffect(() => {
    if (!adopted) return
    if (adopted.start) setStart(adopted.start)
    if (adopted.end) setEnd(adopted.end)
    if (adopted.wallet) setWallet(Number(adopted.wallet))
    if (adopted.stake || adopted.margin_per_trade) setStake(Number(adopted.stake ?? adopted.margin_per_trade))
    if (adopted.max_open) setMaxOpen(Number(adopted.max_open))
    // 币种跟着用户自己的选择走：同步任务只对齐策略与参数，不抢币种
    const all = [
      ...privateList.map((x) => ({ ...x, scope: 'private' as const })),
      ...mineList.map((x) => ({ ...x, scope: 'mine' as const })),
    ]
    const hit = all.find((x) => x.class === adopted.strategy)
    if (hit) {
      setPick(`${hit.scope}|${hit.file}`)
      setScope(hit.scope)
      setCurrent(hit.class)
    } else if (adopted.strategy) {
      setCurrent(String(adopted.strategy))
    }
  }, [adopted, privateList, mineList])

  const r = job?.result
  const s = r?.summary
  const equity = r?.equity ?? []
  const rc = (r as any)?.run_config ?? null
  const mRaw = (r as any)?.metrics ?? null
  const short = Boolean(mRaw?.small_sample)
  const m: any = mRaw && short
    ? { ...mRaw, annual_return_pct: null, benchmark_annual_pct: null, sharpe: null,
        sortino: null, info_ratio: null, volatility_pct: null, bench_volatility_pct: null,
        alpha: null, beta: null }
    : mRaw
  useEffect(() => { setTradeLimit(120); setHistLog(null) }, [job?.id])

  const trades = useMemo(() => {
    const list = [...(r?.trades ?? [])]
    // 开仓时间从早到晚；没开仓时间的用平仓时间兜底
    return list.sort((a: any, b: any) =>
      Number(a.entry_ts ?? a.exit_ts ?? 0) - Number(b.entry_ts ?? b.exit_ts ?? 0))
  }, [r?.trades])
  const usable = Math.floor(wallet * 99) / 100        // freqtrade 只用 99% 做保证金
  const stakeTooBig = stakeMode === 'fixed' && stake > usable
  const running = job?.status === 'queued' || job?.status === 'running'

  // 曲线横轴用时间戳，并补到回测区间首尾，避免"看起来只到最后一笔成交那天"
  const equitySeries = useMemo(() => {
    const pts = (equity as any[])
      .map((p: any) => ({ ts: Date.parse(String(p.date)), equity: Number(p.equity) }))
      .filter((p) => Number.isFinite(p.ts))
      .sort((a, b) => a.ts - b.ts)
    const jobReq = (job as any)?.request ?? {}
    const startStr = jobReq.start || start
    const endStr = jobReq.end || end
    const x0 = Date.parse(`${startStr}T00:00:00`)
    const x1 = Date.parse(`${endStr}T23:59:59`)
    if (!pts.length) return { data: [], x0, x1 }
    if (Number.isFinite(x0) && pts[0].ts > x0) pts.unshift({ ts: x0, equity: pts[0].equity })
    const lastTs = pts[pts.length - 1].ts
    if (Number.isFinite(x1) && lastTs < x1) pts.push({ ts: x1, equity: pts[pts.length - 1].equity })
    const lo = Number.isFinite(x0) ? x0 : pts[0].ts
    const hi = Number.isFinite(x1) ? x1 : lastTs
    const ticks = Array.from({ length: 6 }, (_, i) => lo + ((hi - lo) * i) / 5)
    return { data: pts, x0: lo, x1: hi, ticks }
  }, [equity, job, start, end])

  const benchSeries = useMemo(() => {
    const rows = (m?.benchmark ?? []) as Array<{ date: string; equity: number }>
    return rows.map((x) => ({ ts: Date.parse(x.date), bench: Number(x.equity) }))
  }, [m])

  const mergedSeries = useMemo(() => {
    const eq = (equitySeries.data as any[]).filter((p) => Number.isFinite(p.ts))
    if (!eq.length) return []
    const bench = benchSeries.map((b) => ({ ts: b.ts, v: b.bench })).sort((a, b) => a.ts - b.ts)
    const t0 = Math.min(eq[0].ts, bench.length ? bench[0].ts : eq[0].ts)
    const t1 = Math.max(eq[eq.length - 1].ts, bench.length ? bench[bench.length - 1].ts : eq[eq.length - 1].ts)
    const day = 86400_000
    const out: Array<{ ts: number; equity?: number; bench?: number }> = []
    let ei = 0
    let lastEq: number | undefined
    let bi = 0
    for (let t = t0; t <= t1; t += day) {
      while (ei < eq.length && eq[ei].ts <= t) { lastEq = eq[ei].equity; ei += 1 }
      while (bi < bench.length && bench[bi].ts <= t) bi += 1
      const b = bi > 0 ? bench[bi - 1].v : bench.length ? bench[0].v : undefined
      out.push({ ts: t, equity: lastEq, bench: b })
    }
    return out
  }, [equitySeries, benchSeries])

  const daily = useMemo(() => {
    if (!trades.length) return []
    const map = new Map<string, number>()
    trades.forEach((t: any) => {
      const ts = Number(t.exit_ts ?? 0)
      const d = ts ? new Date(ts).toLocaleDateString('sv-SE') : '—'
      map.set(d, (map.get(d) ?? 0) + Number(t.pnl ?? 0))
    })
    return [...map.entries()].sort().map(([date, pnl]) => ({ date, pnl: Math.round(pnl * 100) / 100 }))
  }, [trades])

  const grouped = useMemo(() => {
    if (!groupDay) return null
    const map = new Map<string, any[]>()
    trades.forEach((t: any) => {
      const ts = t.entry_ts ?? t.exit_ts
      const d = ts
        ? new Date(Number(ts)).toLocaleDateString('sv-SE')   // 本地时区，yyyy-mm-dd
        : '—'
      map.set(d, [...(map.get(d) ?? []), t])
    })
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  }, [trades, groupDay])

  async function deleteHistory(ids: string[]) {
    if (!ids.length) return
    const msg = ids.length === 1
      ? '删除这条历史回测？'
      : `删除选中的 ${ids.length} 条历史回测？`
    if (!window.confirm(msg)) return
    try {
      await api.historyDelete(ids)
      setPicked([])
      setHistory(await api.backtestHistory())
    } catch (e) {
      window.alert(String(e instanceof Error ? e.message : e))
    }
  }

  async function clearHistory() {
    if (!history.length) return
    if (!window.confirm(`清空全部 ${history.length} 条历史回测？明细文件一起删掉，不能恢复`)) return
    try {
      await api.historyDelete([])
      setPicked([])
      setHistory([])
    } catch (e) {
      window.alert(String(e instanceof Error ? e.message : e))
    }
  }

  async function saveCode() {
    const [pScope, pFile] = pick.split('|')
    if (!pScope || !pFile) return
    try {
      const res = await api.saveStrategySource(pScope, pFile, code)
      setDirty(false)
      setMsg(`已保存 ${pFile}（${res.bytes} 字节）`)
    } catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  async function pauseJob() {
    if (!job) return
    try { const r = await api.pauseJob(job.id); setJob({ ...job, paused: r.paused }) }
    catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  async function resumeJob() {
    if (!job) return
    try { const r = await api.resumeJob(job.id); setJob({ ...job, paused: r.paused }) }
    catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  async function cancelJob() {
    if (!job) return
    try {
      await api.cancelJob(job.id)
      setJob({ ...job, status: 'canceled', paused: false, error: '已取消' })
      api.backtestHistory().then(setHistory).catch(() => undefined)
    } catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  async function loadHistory(id: string) {
    try {
      const full = await api.historyItem(id)
      setJob({ id, status: 'done', result: full, created: Date.now() / 1000 })
      setSection('overview'); setTab('detail')
      setMsg('已加载历史回测结果')
    } catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  async function run() {
    setMsg(null)
    if (stakeTooBig) {
      setMsg(`每笔 ${stake}U 超过可用本金 ${usable}U（本金 ${wallet}U 的 99%），调小每笔或加大本金`)
      return
    }
    try {
      const j = await api.createBacktestJob({
        engine: 'freqtrade', strategy: current, scope,
        pairs: selected, start, end, stake, wallet, max_open: maxOpen,
        stoploss: stoploss / 100, tp0: tp0 / 100, tp30: tp30 / 100, tp60: tp60 / 100,
        // 止损与移动止盈不传，后端取运行配置——和实盘跑的是同一份
      })
      const ref: JobRef = {
        id: j.job_id, strategy: current, scope, created: Date.now(),
        params: { start, end, wallet, stake, maxOpen, pairs: selected }, origin: 'workbench',
      }
      publishJob(ref)
      setJob({ id: j.job_id, status: 'queued', created: Date.now() / 1000 })
      setSection('overview')
      setTab('detail')
    } catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
  }

  const pos = (v: number) => (v === 0 ? 'num-flat' : v > 0 ? 'num-pos' : 'num-neg')

  return (
    <div className="jq">
      <div className="jq-sub">
        <div className="jq-title" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <select
            value={pick}
            onChange={(e) => {
              const [nextScope, nextFile] = e.target.value.split('|')
              const meta = (nextScope === 'private' ? privateList : mineList).find((x) => x.file === nextFile)
              setPick(e.target.value)
              setScope(nextScope as 'private' | 'mine')
              if (meta) setCurrent(meta.class)
              setMsg(null)
            }}
            style={{ fontSize: 14, fontWeight: 600, padding: '4px 8px', maxWidth: 320 }}
            title="切换要回测的策略"
          >
            {privateList.length > 0 && (
              <optgroup label="私有策略">
                {privateList.map((x) => (
                  <option key={`private|${x.file}`} value={`private|${x.file}`}>
                    {x.class}（{x.timeframe}）
                  </option>
                ))}
              </optgroup>
            )}
            {mineList.length > 0 && (
              <optgroup label="我的策略">
                {mineList.map((x) => (
                  <option key={`mine|${x.file}`} value={`mine|${x.file}`}>
                    {x.class}（{x.timeframe}）
                  </option>
                ))}
              </optgroup>
            )}
            {!privateList.length && !mineList.length && <option value="">没有可用策略</option>}
          </select>
          <span className="jq-hint">{scope === 'private' ? '私有' : '我的'}</span>
        </div>
        <div className="jq-tabs">
          <button className={tab === 'edit' ? 'jqt on' : 'jqt'} onClick={() => setTab('edit')}>编辑策略</button>
          <button className={tab === 'detail' ? 'jqt on' : 'jqt'} onClick={() => setTab('detail')}>回测详情</button>
        </div>
      </div>

      <div className="jq-status">
        <span className="jq-params" style={{ margin: 0, gap: 8 }}>
          <label>开始 <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label>结束 <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
          <label>本金
            <input className="num" type="number" min={100} step={100} value={wallet}
              onChange={(e) => setWallet(Number(e.target.value))} style={{ width: 96 }} />USDT
          </label>
          <label className={stakeTooBig ? 'bad' : ''} title={`可用本金 ${usable} USDT（本金的 99%）`}>
            每笔
            <select value={stakeMode} onChange={(e) => setStakeMode(e.target.value as 'fixed' | 'percent')}
              style={{ width: 86 }} title="固定=每笔固定金额；按本金%=随余额自动缩放">
              <option value="fixed">固定</option>
              <option value="percent">按本金%</option>
            </select>
            {stakeMode === 'fixed' ? (
              <input className="num" type="number" min={10} step={10} value={stake}
                onChange={(e) => setStake(Number(e.target.value))}
                style={{ width: 76, ...(stakeTooBig ? { borderColor: '#d92d20' } : {}) }} />
            ) : (
              <input className="num" type="number" min={1} max={100} step={1} value={stakePct}
                onChange={(e) => setStakePct(Number(e.target.value))} style={{ width: 60 }} />
            )}
            {stakeMode === 'fixed' ? 'USDT' : '%'}
          </label>
          <label>最多持仓
            <input className="num" type="number" min={1} max={30} value={maxOpen}
              onChange={(e) => setMaxOpen(Number(e.target.value))} style={{ width: 64 }} />
          </label>
          <label title="按保证金算，10% 配 5 倍杠杆等于价格反向 2%">
            止损
            <input className="num" type="number" min={1} step={1} value={stoploss}
              onChange={(e) => setStoploss(Number(e.target.value))} style={{ width: 62 }} />%
          </label>
          <label title="0 到 30 分钟内达到即可止盈">
            止盈≤30分
            <input className="num" type="number" min={0.5} step={0.5} value={tp0}
              onChange={(e) => setTp0(Number(e.target.value))} style={{ width: 62 }} />%
          </label>
          <label title="30 到 60 分钟这一档">
            30-60分
            <input className="num" type="number" min={0.5} step={0.5} value={tp30}
              onChange={(e) => setTp30(Number(e.target.value))} style={{ width: 62 }} />%
          </label>
          <label title="超过 60 分钟仍持仓的止盈线">
            60分以上
            <input className="num" type="number" min={0.5} step={0.5} value={tp60}
              onChange={(e) => setTp60(Number(e.target.value))} style={{ width: 62 }} />%
          </label>
        </span>
        <span className="jq-sep" />
        <span className="stat-line">状态
          <span className={`chip ${job?.status === 'running' ? 'chip-on' : job?.status === 'error' ? 'chip-off' : ''}`}>
            {job?.status === 'running' ? (job.paused ? '已暂停' : '回测中')
              : job?.status === 'queued' ? `排队中${job.queue_ahead ? `（前 ${job.queue_ahead} 个）` : ''}`
              : job?.status === 'done' ? '已完成'
              : job?.status === 'canceled' ? '已取消'
              : job?.status === 'error' ? '失败' : '未运行'}
          </span>
        </span>
        <span className="jq-sep" />
        <span className="stat-line">
          <button className={`linkbtn ${showPairs ? 'on' : ''}`} onClick={() => setShowPairs(!showPairs)}>
            选择币种 {selected.length}/{pairs.length}
          </button>
        </span>
        <div className="jq-actions">
          <button className="jqbtn primary" onClick={run}
            disabled={running || !selected.length || start >= end || stakeTooBig}
            title={stakeTooBig ? `每笔不能超过可用本金 ${usable} USDT` : ''}>
            {running ? '运行中…' : '运行回测'}
          </button>
          {job?.status === 'running' && (
            job.paused
              ? <button className="jqbtn" onClick={resumeJob}>继续</button>
              : <button className="jqbtn" onClick={pauseJob}>暂停</button>
          )}
          {(running || job?.status === 'queued') && <button className="jqbtn" onClick={cancelJob}>取消</button>}
          <button className="jqbtn" onClick={saveCode} disabled={!dirty || running}>保存代码</button>
        </div>
      </div>

      {showPairs && (
        <div className="pair-panel">
          <div className="pair-panel-bar">
            <button className="jqbtn small" onClick={() => setSelected(pairs)}>全选</button>
            <button className="jqbtn small" onClick={() => setSelected([])}>全不选</button>
            <button className="jqbtn small" onClick={() => setSelected(pairs.filter((p) => p.includes('BTC') || p.includes('ETH') || p.includes('SOL')))}>只选主流</button>
            <span className="jq-hint">已选 {selected.length} / {pairs.length}，回测用的就是这些</span>
          </div>
          <div className="pairgrid">
            {pairs.map((p) => (
              <label key={p} className="pairitem">
                <input type="checkbox" checked={selected.includes(p)}
                       onChange={(e) => setSelected(e.target.checked ? [...selected, p] : selected.filter((x) => x !== p))} />
                {p.replace(':USDT', '')}
              </label>
            ))}
          </div>
        </div>
      )}

      {msg && <div className="toast">{msg}</div>}
      {job?.status === 'error' && <div className="error">{job.error}</div>}
      {job?.status === 'canceled' && <div className="toast">这次回测已取消，可重新点运行回测</div>}

      <div className="jq-mobilenav">
        <select value={section} onChange={(e) => setSection(e.target.value as Section)}>
          {NAV.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </div>

      <div className="jq-body">
        <aside className="jq-side">
          {NAV.map(([key, label]) => (
            <button key={key} className={section === key ? 'jqnav on' : 'jqnav'} onClick={() => setSection(key as Section)}>
              {label}
            </button>
          ))}
          <div className="jq-side-foot">
            <div>策略收益 <b className={pos(s?.net_pct ?? 0)}>{s ? `${s.net_pct}%` : '—'}</b></div>
            <div>胜率 <b>{s ? `${s.win_rate}%` : '—'}</b></div>
            <div>盈亏比 <b>{s ? s.profit_factor : '—'}</b></div>
            <div>最大回撤 <b>{s ? `${s.max_drawdown_pct}%` : '—'}</b></div>
          </div>
        </aside>

        <main className="jq-main">
          {tab === 'edit' && (
            <>
              <textarea className="code jq-code" spellCheck={false} value={code}
                        onChange={(e) => { setCode(e.target.value); setDirty(true) }} />
              <div className="jq-params">
                <span className="jq-hint">参数和币种在最上面那行改，这里只写代码</span>
              </div>
            </>
          )}

          {tab === 'detail' && section === 'history' && (
            <>
              <div className="jq-metrics">
                <div className="jq-metric"><span>历史次数</span><b>{history.length}</b></div>
                <div className="jq-metric"><span>完成</span><b>{history.filter((h) => h.status === 'done').length}</b></div>
                <div className="jq-metric"><span>取消/失败</span>
                  <b>{history.filter((h) => h.status !== 'done').length}</b></div>
                <div className="jq-metric"><span>说明</span><b>点某一行加载当时结果</b></div>
              </div>
              <div className="tbl-tools">
                <label className="pickall">
                  <input type="checkbox" checked={!!history.length && picked.length === history.length}
                    onChange={(e) => setPicked(e.target.checked ? history.map((h) => h.id) : [])} />
                  全选
                </label>
                <span className="muted">已选 {picked.length} / {history.length}</span>
                <div className="spacer" />
                <button className="jqbtn" disabled={!picked.length}
                  onClick={() => deleteHistory(picked)}>删除选中</button>
                <button className="jqbtn" disabled={!history.length} onClick={clearHistory}>清空全部</button>
              </div>

              <table className="jq-table">
                <thead>
                  <tr><th className="pick"></th><th>完成时间</th><th>策略</th><th>区间</th><th>本金</th><th>每笔</th>
                    <th>币种</th><th>笔数</th><th>收益率</th><th>回撤</th><th>胜率</th><th className="act">操作</th></tr>
                </thead>
                <tbody>
                  {history.map((h) => (
                    <tr key={h.id}>
                      <td className="pick">
                        <input type="checkbox" checked={picked.includes(h.id)}
                          onChange={(e) => setPicked((cur) => e.target.checked
                            ? [...cur, h.id] : cur.filter((x) => x !== h.id))} />
                      </td>
                      <td>{new Date(h.finished * 1000).toLocaleString('zh-CN', { hour12: false }).slice(5, 16)}</td>
                      <td>{h.strategy ?? '-'}</td>
                      <td>{h.start} ~ {h.end}</td>
                      <td>{h.wallet ?? '-'}</td>
                      <td>{h.stake ?? '-'}</td>
                      <td>{(h.pairs ?? []).length}</td>
                      <td>{h.summary?.trades ?? '-'}</td>
                      <td className={pos(h.summary?.net_pct ?? 0)}>
                        {h.summary ? `${h.summary.net_pct}%` : h.status}
                      </td>
                      <td>{h.summary ? `${h.summary.max_drawdown_pct}%` : '-'}</td>
                      <td>{h.summary ? `${h.summary.win_rate}%` : '-'}</td>
                      <td className="act">
                        {h.status === 'done'
                          ? <button className="jqbtn" onClick={() => loadHistory(h.id)}>查看</button>
                          : <span className="jq-hint">{h.error?.slice(0, 12) ?? '—'}</span>}
                        <button className="jqbtn danger" onClick={() => deleteHistory([h.id])}>删除</button>
                      </td>
                    </tr>
                  ))}
                  {!history.length && <tr><td colSpan={12} className="empty">还没有历史回测，跑一次就会记下来</td></tr>}
                </tbody>
              </table>
            </>
          )}

          {tab === 'detail' && section === 'overview' && (
            <>
              <div className="jq-metrics">
                {[
                  ['最多持仓', rc?.max_open != null ? `${rc.max_open} 笔` : '—', ''],
                  ['实际最大持仓', (rc?.max_concurrent ?? r?.max_concurrent) != null
                    ? `${rc?.max_concurrent ?? r.max_concurrent} 笔${(r as any)?.summary?.batches > 1 ? '（单批峰值）' : ''}`
                    : '—', ''],
                  ['止损', rc?.stoploss_pct != null
                    ? <>{rc.stoploss_pct}%<small className="metric-sub">≈价格 {(rc.stoploss_pct / 5).toFixed(1)}%</small></>
                    : '—', 'up'],
                  ['止盈 ≤30分', rc?.tp0_pct != null ? `${rc.tp0_pct}%` : '—', 'pnl'],
                  ['止盈 30-60分', rc?.tp30_pct != null ? `${rc.tp30_pct}%` : '—', 'pnl'],
                  ['止盈 60分以上', rc?.tp60_pct != null ? `${rc.tp60_pct}%` : '—', 'pnl'],
                  ['策略收益', s ? `${s.net_pct}%` : '—', 'pnl'],
                  ['扣成本后收益', (r as any)?.costs ? `${(r as any).costs.net_pct_after}%` : '—', 'pnl'],
                  ['资金费', (r as any)?.costs ? `${(r as any).costs.funding_fee} U` : '—', 'up'],
                  ['滑点', (r as any)?.costs ? `${(r as any).costs.slippage} U` : '—', 'up'],
                  ['策略年化收益', m?.annual_return_pct != null ? `${m.annual_return_pct}%` : '—', 'pnl'],
                  ['超额收益', m?.excess_return_pct != null ? `${m.excess_return_pct}%` : '—', 'pnl'],
                  ['基准收益', m?.benchmark_return_pct != null ? `${m.benchmark_return_pct}%` : '—', ''],
                  ['阿尔法', m?.alpha ?? '—', ''],
                  ['贝塔', m?.beta ?? '—', ''],
                  ['夏普比率', m?.sharpe ?? '—', ''],
                  ['索提诺比率', m?.sortino ?? '—', ''],
                  ['信息比率', m?.info_ratio ?? '—', ''],
                  ['最大回撤', s ? `${s.max_drawdown_pct}%` : '—', 'up'],
                  ['胜率', s ? `${s.win_rate}%` : '—', ''],
                  ['盈亏比', s ? s.profit_factor : '—', ''],
                  ['日均超额收益', m?.avg_excess_daily_pct != null ? `${m.avg_excess_daily_pct}%` : '—', ''],
                  ['日胜率', m?.daily_win_pct != null ? `${m.daily_win_pct}%` : '—', ''],
                  ['策略波动率', m?.volatility_pct != null ? `${m.volatility_pct}%` : '—', ''],
                  ['基准波动率', m?.bench_volatility_pct != null ? `${m.bench_volatility_pct}%` : '—', ''],
                  ['交易笔数', s ? s.trades : '—', ''],
                  ['盈利 / 亏损', s ? `${Math.round((s.win_rate / 100) * s.trades)} / ${s.trades - Math.round((s.win_rate / 100) * s.trades)}` : '—', ''],
                  ['最大回撤区间', m?.max_drawdown_span?.[0] ? `${m.max_drawdown_span[0]} → ${m.max_drawdown_span[1]}` : '—', 'small'],
                  ['参与币种', r ? `${r.pairs_traded ?? '—'} / ${r.pairs_tested ?? '—'}` : '—', ''],
                ].map(([label, value, tone]) => (
                  <div className={`jq-metric ${tone === 'small' ? 'sm' : ''}`} key={String(label)}>
                    <span>{label}</span>
                    <b className={tone === 'pnl'
                      ? (typeof value === 'string' && value.startsWith('-') ? 'num-neg' : 'num-pos')
                      : tone === 'up' ? 'num-neg' : ''}>{value as React.ReactNode}</b>
                  </div>
                ))}
              </div>

              {short && (
                <div className="jq-hint" style={{ margin: '6px 0 0' }}>
                  样本只有 {mRaw?.sample_days ?? 0} 个交易日，年化、夏普、波动率、alpha/beta 已隐藏（不足 30 天算出来会失真）
                </div>
              )}

              <div className="jq-chartbar">
                <span className="jq-chip on">全部</span>
                <span className="jq-chip">基准 BTC</span>
                <span className="jq-chip">每日盈亏</span>
                <span className="jq-hint">
                  时间：{(job as any)?.request?.start || start} — {(job as any)?.request?.end || end}
                  {s?.trades ? `　成交 ${s.trades} 笔，曲线按平仓顺序累加` : ''}
                </span>
              </div>

              <div className="jq-chart">
                <ResponsiveContainer width="100%" height={280}>
                  <ComposedChart data={mergedSeries}>
                    <defs>
                      <linearGradient id="jqEq" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#3b82f6" stopOpacity={0.25} />
                        <stop offset="100%" stopColor="#3b82f6" stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="#eef1f5" />
                    <XAxis dataKey="ts" type="number" domain={[equitySeries.x0, equitySeries.x1]}
                      tick={{ fontSize: 11 }} stroke="#9aa4b2"
                      ticks={equitySeries.ticks}
                      tickFormatter={(v: number) => {
                        const d = new Date(v); const p = (n: number) => String(n).padStart(2, '0')
                        return `${p(d.getMonth() + 1)}-${p(d.getDate())}`
                      }}
                      minTickGap={40} />
                    <YAxis domain={['auto', 'auto']} stroke="#9aa4b2" width={62} tick={{ fontSize: 11 }} />
                    <Tooltip
                      contentStyle={{ background: '#fff', border: '1px solid #e3e6eb', fontSize: 12 }}
                      labelFormatter={(v: number) => new Date(v).toLocaleString('zh-CN', { hour12: false })} />
                    <Area type="monotone" dataKey="equity" name="策略收益" stroke="#3b82f6" strokeWidth={1.6}
                      fill="url(#jqEq)" dot={false} />
                    <Line type="monotone" dataKey="bench" name="基准（BTC 买入持有）" stroke="#e08a3c"
                      strokeWidth={1.4} dot={false} connectNulls />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>

              <div className="jq-subchart">
                <ResponsiveContainer width="100%" height={120}>
                  <BarChart data={daily}>
                    <CartesianGrid stroke="#eef1f5" />
                    <XAxis dataKey="date" hide />
                    <YAxis stroke="#9aa4b2" width={62} tick={{ fontSize: 11 }} />
                    <Tooltip contentStyle={{ background: '#fff', border: '1px solid #e3e6eb', fontSize: 12 }} />
                    <Bar dataKey="pnl" fill="#94a3b8" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </>
          )}

          {tab === 'detail' && section === 'trades' && (
            <>
              <div className="jq-chartbar">
                <button className="jqbtn" onClick={() => setGroupDay(!groupDay)}>
                  {groupDay ? '平铺显示' : 'Group by day'}
                </button>
                <button className="jqbtn" disabled={!job?.id || !trades.length}
                  onClick={() => job && api.exportTrades(job.id).catch((e) => setMsg(String(e)))}>
                  导出 Excel
                </button>
                <span className="jq-hint">共 {trades.length} 笔 · {Object.keys(r?.by_pair ?? {}).length} 个币种</span>
                {trades.length > tradeLimit && (
                  <button className="jqbtn" onClick={() => setTradeLimit((n) => n + 200)}>
                    再显示 200 笔（已显示 {Math.min(tradeLimit, trades.length)}）
                  </button>
                )}
              </div>
              <table className="jq-table">
                <thead>
                  <tr><th>开仓时间</th><th>平仓时间</th><th>标的</th><th>方向</th><th>成交价</th><th>平仓价</th>
                    <th>盈亏</th><th>平仓原因</th></tr>
                </thead>
                <tbody>
                  {groupDay && grouped
                    ? grouped.map(([day, list]) => (
                        <>
                          <tr className="jq-dayrow" key={day}><td colSpan={8}>{day}　{list.length} 笔　合计 {list.reduce((a, t) => a + Number(t.pnl ?? 0), 0).toFixed(2)}</td></tr>
                          {list.map((t: any, i: number) => <TradeRow key={day + i} t={t} />)}
                        </>
                      ))
                    : trades.slice(0, tradeLimit).map((t: any, i: number) => <TradeRow key={i} t={t} />)}
                  {!trades.length && <tr><td colSpan={8} className="empty">暂无成交</td></tr>}
                </tbody>
              </table>
            </>
          )}

          {tab === 'detail' && section === 'daily' && (
            <table className="jq-table">
              <thead><tr><th>日期</th><th>盈亏（USDT）</th></tr></thead>
              <tbody>
                {daily.map((d) => (
                  <tr key={d.date}><td>{d.date}</td><td className={pos(d.pnl)}>{d.pnl.toFixed(2)}</td></tr>
                ))}
                {!daily.length && <tr><td colSpan={2} className="empty">暂无数据</td></tr>}
              </tbody>
            </table>
          )}

          {tab === 'detail' && section === 'perf' && (
            <table className="jq-table">
              <thead><tr><th>币种</th><th>笔数</th><th>盈亏（USDT）</th></tr></thead>
              <tbody>
                {Object.values(r?.by_pair ?? {}).map((v: any) => (
                  <tr key={v.pair}><td>{String(v.pair).replace(':USDT', '')}</td><td>{v.trades}</td><td className={pos(v.pnl)}>{v.pnl.toFixed(2)}</td></tr>
                ))}
                {!r?.by_pair && <tr><td colSpan={3} className="empty">跑一次回测后显示</td></tr>}
              </tbody>
            </table>
          )}

          {tab === 'detail' && section === 'log' && (
            <>
              <div className="jq-chartbar">
                {running ? (
                  <>
                    <span className="jq-hint">
                      {liveProg && liveProg.pct < 100
                        ? `${liveBatch ? `第 ${liveBatch.done}/${liveBatch.total} 批 · ` : ''}进度 ${liveProg.pct}%（${liveProg.done}/${liveProg.total}）`
                        : liveProg ? '计算完成，正在汇总结果…'
                        : (liveBatch ? `第 ${liveBatch.done}/${liveBatch.total} 批 · 加载数据` : '启动中')}
                      {memPct !== null ? ` · 内存 ${memPct}%` : ''}
                      {elapsed ? ` · 已用 ${Math.floor(elapsed / 60)}分${String(elapsed % 60).padStart(2, '0')}秒` : ''}
                      {eta != null ? ` · 约剩 ${Math.max(0, Math.floor(eta / 60))}分` : ''}
                    </span>
                    <div className="bt-progress">
                      <i style={{ width: `${liveProg?.pct ?? 3}%` }} />
                    </div>
                  </>
                ) : (
                  <span className="jq-hint">
                    日志长度 {(r?.log ?? '').length.toLocaleString()} 字符
                    {(r?.summary as any)?.batches ? ` · ${(r.summary as any).batches} 批合并` : ''}
                  </span>
                )}
              </div>
              <pre className="jq-log">{(running
                ? (liveLog.join('\n') || '正在启动回测进程…')
                : ((r?.log as string)?.trim() || histLog?.trim()
                  || '历史回测的日志默认不加载，点下面的按钮再取（几十 KB，手机上会卡）'))}</pre>
              {!running && !(r?.log as string)?.trim() && job?.id && (
                <button className="jqbtn" onClick={async () => {
                  try { const d = await api.historyLog(job.id); setHistLog(d.log) }
                  catch (e) { setMsg(String(e instanceof Error ? e.message : e)) }
                }}>加载这次回测的日志</button>
              )}
            </>
          )}

          {tab === 'detail' && section === 'code' && (
            <pre className="jq-log">{code || '选择左侧策略后显示源码'}</pre>
          )}
        </main>
      </div>
    </div>
  )
}

function fmtTs(ms: any, fallback?: string): string {
  const v = Number(ms ?? 0)
  if (v > 0) {
    const d = new Date(v)
    const p = (n: number) => String(n).padStart(2, '0')
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
  }
  if (fallback) return String(fallback).replace('T', ' ').slice(0, 19)
  return '—'
}


/** 价格按量级给精度：PEPE 这种 3.6e-6 用两位小数就成了 0.00 */
function fmtPrice(v: any): string {
  const n = Number(v)
  if (!isFinite(n)) return '—'
  if (n >= 1000) return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (n >= 1) return n.toFixed(4).replace(/0+$/, '').replace(/\.$/, '')
  if (n >= 0.01) return n.toFixed(5).replace(/0+$/, '').replace(/\.$/, '')
  return n.toPrecision(4).replace(/0+$/, '')
}

function TradeRow({ t }: { t: any }) {
  const pnl = Number(t.pnl ?? 0)
  return (
    <tr>
      <td>{fmtTs(t.entry_ts, t.entry_date)}</td>
      <td>{fmtTs(t.exit_ts, t.exit_date)}</td>
      <td>{String(t.pair).replace(':USDT', '')}</td>
      <td>{t.side === 'short' ? '卖' : '买'}</td>
      <td>{fmtPrice(t.entry_price)}</td>
      <td>{fmtPrice(t.exit_price)}</td>
      <td className={pnl >= 0 ? 'num-pos' : 'num-neg'}>{pnl.toFixed(2)}</td>
      <td>{t.reason}</td>
    </tr>
  )
}
