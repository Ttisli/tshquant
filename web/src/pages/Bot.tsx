import { useEffect, useMemo, useRef, useState } from 'react'
import { api, botApi, type BotSnapshot, type BotStrategy, type WsState } from '../api'

const JOB_KEY = 'qlab_bot_state'

function wsLagText(ws: WsState | null): string {
  const last = (ws?.history ?? []).slice(-1)[0]
  if (last) return `${last.median_ms} / ${last.max_ms} ms`
  const items = Object.values(ws?.pairs ?? {})
  const med = items.map((p) => p.lag_ms_median).filter((v): v is number => typeof v === 'number')
  if (!med.length) return '—'
  const avg = med.reduce((a, b) => a + b, 0) / med.length
  const worst = Math.max(...items.map((p) => p.lag_ms_median ?? 0))
  return `${Math.round(avg)} / ${Math.round(worst)} ms`
}

function nextCloseIn(ws: WsState | null, nowMs: number): number {
  const bar = ws?.bar_ms || 300000
  return Math.max(0, Math.round(((Math.floor(nowMs / bar) + 1) * bar - nowMs) / 1000))
}

export default function Bot() {
  const [snap, setSnap] = useState<BotSnapshot | null>(null)
  const [logLimit, setLogLimit] = useState(200)
  const [stuck, setStuck] = useState(true)          // 贴着最新；往上翻看历史时暂停自动跳
  const [rawLog, setRawLog] = useState(false)       // 是否连心跳这类噪音一起看
  const logBox = useRef<HTMLDivElement>(null)
  const [strategies, setStrategies] = useState<BotStrategy[]>([])
  const [strategy, setStrategy] = useState('')
  const [pairs, setPairs] = useState<string[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [stake, setStake] = useState(150)
  const [stakeMode, setStakeMode] = useState<'fixed' | 'percent'>('fixed')
  const [stakePct, setStakePct] = useState(10)
  const [maxOpen, setMaxOpen] = useState(10)
  const [dryRun, setDryRun] = useState(false)
  const [stoploss, setStoploss] = useState(5)          // 百分比，负号由后端补
  const [trailing, setTrailing] = useState(true)
  const [trailStart, setTrailStart] = useState(4)
  const [trailGap, setTrailGap] = useState(3)
  const [tp0, setTp0] = useState(4)
  const [tp30, setTp30] = useState(2)
  const [tp60, setTp60] = useState(1)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [screening, setScreening] = useState(false)
  const [evPageData, setEvPageData] = useState<{ items: import('../api').BotEvent[]; total: number; page: number; pages: number } | null>(null)
  const [evPageNo, setEvPageNo] = useState(0)
  const [ws, setWs] = useState<WsState | null>(null)
  const [nowTs, setNowTs] = useState(Date.now())
  const timer = useRef<number | null>(null)

  useEffect(() => {
    botApi.strategies().then((r) => {
      setStrategies(r.items)
      if (r.current) setStrategy(r.current)
      else if (r.items.length) setStrategy(r.items[0].class)
    }).catch(() => undefined)
    api.pairs().then((r) => {
      const list = r.swap.length ? r.swap : r.default
      setPairs(list)
      setPicked(list.slice(0, 10))
    }).catch(() => undefined)
    const saved = localStorage.getItem(JOB_KEY)
    if (saved) {
      try {
        const s = JSON.parse(saved)
        if (!s.running) {
          if (typeof s.stake === 'number') setStake(s.stake)
          if (typeof s.maxOpen === 'number') setMaxOpen(s.maxOpen)
          if (Array.isArray(s.picked) && s.picked.length) setPicked(s.picked)
          if (typeof s.strategy === 'string' && s.strategy) setStrategy(s.strategy)
          if (typeof s.dryRun === 'boolean') setDryRun(s.dryRun)
        }
      } catch { /* ignore */ }
    }
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [])

  useEffect(() => {
    const tickWs = () => botApi.wsState().then(setWs).catch(() => undefined)
    tickWs()
    const wsTimer = window.setInterval(tickWs, 2000)
    const clock = window.setInterval(() => setNowTs(Date.now()), 1000)
    return () => { window.clearInterval(wsTimer); window.clearInterval(clock) }
  }, [])

  useEffect(() => {
    const tick = () => botApi.status().then(setSnap).catch(() => undefined)
    tick()
    timer.current = window.setInterval(tick, 5000)
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [])

  useEffect(() => {
    botApi.eventsPage(evPageNo).then(setEvPageData).catch(() => undefined)
  }, [evPageNo, snap?.events?.length])

  const info = snap?.info ?? {}
  const running = snap?.running ?? false
  const syncedKey = useRef<string>('')

  useEffect(() => {
    if (!running) return
    const key = `${info.strategy}|${info.started ?? ''}|${(snap?.whitelist ?? []).length}`
    if (syncedKey.current === key) return
    syncedKey.current = key
    if (info.strategy) setStrategy(info.strategy)
    if (typeof info.stake === 'number') setStake(info.stake)
    const risk = (info as any).risk
    if (risk) {
      if (typeof risk.stoploss === 'number') setStoploss(Math.round(risk.stoploss * 1000) / 10)
      if (typeof risk.trailing === 'boolean') setTrailing(risk.trailing)
      if (typeof risk.trailing_start === 'number') setTrailStart(Math.round(risk.trailing_start * 1000) / 10)
      if (typeof risk.trailing_gap === 'number') setTrailGap(Math.round(risk.trailing_gap * 1000) / 10)
      if (typeof risk.tp0 === 'number') setTp0(Math.round(risk.tp0 * 1000) / 10)
      if (typeof risk.tp30 === 'number') setTp30(Math.round(risk.tp30 * 1000) / 10)
      if (typeof risk.tp60 === 'number') setTp60(Math.round(risk.tp60 * 1000) / 10)
    }
    if (typeof info.max_open === 'number') setMaxOpen(info.max_open)
    if (typeof info.dry_run === 'boolean') setDryRun(info.dry_run)
    const live = snap?.whitelist ?? []
    if (live.length) setPicked(live)
    else if (Array.isArray(info.pairs) && info.pairs.length) setPicked(info.pairs)
  }, [running, info.strategy, info.started, info.stake, info.max_open, info.dry_run, snap?.whitelist, info.pairs])
  useEffect(() => {
    localStorage.setItem(JOB_KEY, JSON.stringify({ stake, maxOpen, picked, strategy, dryRun, running }))
  }, [stake, maxOpen, picked, strategy, dryRun, running])

  const profit = snap?.profit ?? {}
  const chosen = strategies.find((s) => s.class === strategy)

  async function start() {
    if (!strategy) { setMsg('先选策略'); return }
    if (!picked.length) { setMsg('先选币种'); return }
    setBusy(true); setMsg(null)
    try {
      await botApi.start({ strategy, scope: chosen?.scope ?? 'private', pairs: picked,
        stake, max_open: maxOpen, dry_run: dryRun,
        stake_mode: stakeMode, stake_pct: stakePct,
        stoploss: Math.abs(stoploss) / 100, trailing,
        trailing_start: Math.abs(trailStart) / 100, trailing_gap: Math.abs(trailGap) / 100,
        tp0: Math.abs(tp0) / 100, tp30: Math.abs(tp30) / 100, tp60: Math.abs(tp60) / 100 })
      setMsg(`已启动 ${strategy}（${dryRun ? '本地试跑' : 'OKX 模拟盘实单'}），启动要约 1 分钟`)
      setSnap(await botApi.status())
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    } finally { setBusy(false) }
  }

  async function stop() {
    setBusy(true)
    try {
      await botApi.stop()
      setMsg('已发出停止')
      setSnap(await botApi.status())
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    } finally { setBusy(false) }
  }

  const totalOpen = useMemo(
    () => (snap?.open_trades ?? []).reduce((a, t) => a + (t.profit_abs ?? 0), 0), [snap])
  // 日志只留末尾 N 行并按级别上色；停在底部就跟随，翻上去看历史时不拽回来
  const logLevel = (line: string) =>
    /ERROR|Traceback|Exception/.test(line) ? 'lv-err'
      : /WARNING/.test(line) ? 'lv-warn'
      : /INFO/.test(line) ? 'lv-info' : 'lv-dim'
  // 日志整理：滤心跳噪音、连续重复行合并成 ×N、错误附带的多行响应体折算成「+N 行」
  const logLines = useMemo(() => {
    const all = snap?.log ?? []
    const noise = (l: string) => !rawLog && /Bot heartbeat|Wallets synced|Updating \d+ open orders/.test(l)
    const isHead = (l: string) => /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - /.test(l)
    const strip = (l: string) => l.replace(/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - /, '')

    const rows: Array<{ kind: 'head' | 'tail'; text: string; key: string; count: number; cont: number; level: string }> = []
    for (const line of all) {
      if (noise(line)) continue
      if (!isHead(line)) {                       // 不以时间戳开头的都是上一条的续行（HTML、堆栈）
        const last = rows[rows.length - 1]
        if (last && last.kind === 'head') last.cont += 1
        else rows.push({ kind: 'tail', text: line.slice(0, 160), key: line, count: 1, cont: 0, level: 'lv-dim' })
        continue
      }
      const key = strip(line)
      const last = rows[rows.length - 1]
      if (last && last.kind === 'head' && last.key === key) { last.count += 1; continue }
      rows.push({ kind: 'head', text: line, key, count: 1, cont: 0, level: logLevel(line) })
    }
    const out = rows.slice(-logLimit)
    // 窗口最前面剩下的续行属于被切掉的上一行日志，直接丢掉，别让它孤零零挂在顶上
    while (out.length && out[0].kind === 'tail') out.shift()
    return out
  }, [snap?.log, logLimit, rawLog])
  const scrollLogToBottom = () => {
    const el = logBox.current
    if (el) el.scrollTop = el.scrollHeight
  }
  useEffect(() => {
    if (!stuck) return
    const el = logBox.current
    if (el) el.scrollTop = el.scrollHeight
  }, [logLines, stuck])

  const pnlClass = (v: number) => (v === 0 ? 'num-flat' : v > 0 ? 'num-pos' : 'num-neg')

  return (
    <>
      <section className="panel panel-flush">
        <div className="ov">
          <div className="ov-hero">
            <div className="ov-hero-label">账户总额（USDT）</div>
            <div className="ov-hero-value">
              {snap?.balance && 'balance' in snap.balance
                ? Number((snap.balance as any).balance ?? 0).toFixed(2)
                : '—'}<em>USDT</em>
            </div>
            <div className="ov-hero-sub">
              <span>总盈亏 <b className={pnlClass(Number(profit.profit_all_abs ?? 0))}>
                {Number(profit.profit_all_abs ?? 0).toFixed(2)}</b>
                <span className={pnlClass(Number(profit.profit_all_pct ?? 0))}>
                  （{Number(profit.profit_all_pct ?? 0).toFixed(2)}%）</span></span>
              <span>已平仓 <b className={pnlClass(Number(profit.profit_closed_abs ?? 0))}>
                {Number(profit.profit_closed_abs ?? 0).toFixed(2)}</b></span>
              <span>浮动 <b className={pnlClass(totalOpen)}>{totalOpen.toFixed(2)}</b></span>
            </div>
            <div className="ov-chips">
              <span className={`chip ${running ? 'chip-on' : 'chip-off'}`}><i />{running ? '运行中' : '已停止'}</span>
              <span className="chip">{info.strategy ?? '未选策略'}</span>
              <span className="chip">持仓 {(snap?.open_trades ?? []).length} / {info.max_open ?? '-'}</span>
            </div>
          </div>

          <div className="ov-stats">
            <div className="ov-stat"><span>账户可用</span>
              <b>{snap?.balance && 'available' in snap.balance
                ? Number((snap.balance as any).available ?? 0).toFixed(2) : '—'}<small>USDT</small></b></div>
            <div className="ov-stat"><span>每笔保证金</span><b>{info.stake ?? '-'}<small>USDT</small></b></div>
            <div className="ov-stat"><span>币种数</span><b>{(info.pairs ?? []).length || '-'}<small>个</small></b></div>
            <div className="ov-stat"><span>成交笔数</span><b>{profit.closed_trades ?? 0}<small>笔</small></b></div>
            <div className="ov-stat"><span>胜率</span><b>{profit.winrate ?? 0}<small>%</small></b></div>
            <div className="ov-stat"><span>杠杆</span><b>5<small>倍</small></b></div>
            <div className="ov-stat"><span>止损 · 交易所侧</span>
              <b>{info.risk
                ? `${Math.round((info.risk as any).stoploss * 1000) / 10}%`
                : '-'}
                <small>{info.risk
                  ? ` 约价格 ${(Math.round((info.risk as any).stoploss * 1000) / 10 / 5).toFixed(1)}%`
                  : ''}</small></b></div>
          </div>
        </div>

        <div className="ov-feed">
          <span className="item"><i className={`dot ${snap?.gateway ? '' : 'off'}`} />请求网关
            <b>{snap?.gateway ? '正常' : '未启用'}</b></span>
          <span className="sep" />
          <span className="item"><i className={`dot ${ws?.connected ? '' : 'off'}`} />行情哨兵
            <b>{ws?.connected ? 'WS 在线' : '未连接'}</b></span>
          <span className="sep" />
          <span className="item">收盘延迟
            <b className={(ws?.history ?? []).slice(-1)[0]?.max_ms > 3000 ? 'num-neg' : ''}>{wsLagText(ws)}</b>
            <span className="bar">
              {(ws?.history ?? []).slice(-20).map((h) => (
                <i key={h.ts} className={h.max_ms > 3000 ? 'warn' : ''}
                   title={`${new Date(h.ts).toLocaleTimeString()} 中位 ${h.median_ms}ms`}
                   style={{ height: Math.max(2, Math.min(14, h.max_ms / 200)) }} />
              ))}
            </span>
          </span>
          <span className="sep" />
          <span className="item">距下根收盘 <b>{nextCloseIn(ws, nowTs)}</b> 秒</span>
        </div>

        <div className="tbl-title">当前持仓 <span>{(snap?.open_trades ?? []).length
          ? `共 ${(snap?.open_trades ?? []).length} 笔，浮动 ${totalOpen.toFixed(2)} USDT` : '空仓'}</span></div>
        <table className="jq-table">
          <thead>
            <tr><th>持仓</th><th>开仓价</th><th>现价</th><th>保证金（USDT）</th><th>杠杆</th><th>浮动盈亏（USDT）</th><th>收益率</th><th>开仓时间</th></tr>
          </thead>
          <tbody>
            {(snap?.open_trades ?? []).map((t) => (
              <tr key={`${t.pair}-${t.open_date}`}>
                <td>{t.pair}</td>
                <td>{t.open_rate}</td>
                <td>{t.current_rate}</td>
                <td>{t.stake}</td>
                <td>{t.leverage ?? '-'}</td>
                <td className={pnlClass(t.profit_abs ?? 0)}>{(t.profit_abs ?? 0).toFixed(2)}</td>
                <td className={pnlClass(t.profit_pct ?? 0)}>{(t.profit_pct ?? 0).toFixed(2)}%</td>
                <td>{String(t.open_date ?? '').slice(5, 16)}</td>
              </tr>
            ))}
            {!(snap?.open_trades ?? []).length && <tr><td colSpan={8} className="empty">没有持仓</td></tr>}
          </tbody>
        </table>
      </section>
      <section className="panel">
        <div className="panel-head">
          <h2>交易机器人 · {running ? `运行中（${info.strategy}）` : '未运行'}</h2>
          <div className="row">
            <span className={`jq-chip ${running ? 'on' : ''}`}>
              {running ? (info.dry_run ? '本地试跑' : 'OKX 模拟盘') : '未运行'}
            </span>
            <button className="jqbtn primary" onClick={start} disabled={busy || running}>启动</button>
            <button className="jqbtn" onClick={stop} disabled={busy || !running}>停止</button>
          </div>
        </div>

        <div className="jq-params">
          <label>策略
            <select value={strategy} onChange={(e) => setStrategy(e.target.value)} disabled={running}>
              {strategies.map((s) => (
                <option key={`${s.scope}-${s.class}`} value={s.class}>
                  {s.class}（{s.scope === 'private' ? '私有' : '我的'} · {s.timeframe}）
                </option>
              ))}
              {!strategies.length && <option value="">没有可用策略</option>}
            </select>
          </label>
          <label>每笔保证金
            <select value={stakeMode} onChange={(e) => setStakeMode(e.target.value as 'fixed' | 'percent')}
              disabled={running} style={{ width: 88 }}>
              <option value="fixed">固定</option>
              <option value="percent">按本金%</option>
            </select>
            {stakeMode === 'fixed' ? (
              <input type="number" value={stake} min={10} step={10} style={{ width: 84 }}
                onChange={(e) => setStake(Number(e.target.value))} disabled={running} />
            ) : (
              <input type="number" value={stakePct} min={1} max={100} step={1} style={{ width: 62 }}
                onChange={(e) => setStakePct(Number(e.target.value))} disabled={running} />
            )}
            <span className="unit">{stakeMode === 'fixed' ? 'USDT' : '%'}</span>
          </label>
          <label>最多持仓
            <input type="number" value={maxOpen} min={1} max={30} style={{ width: 70 }}
              onChange={(e) => setMaxOpen(Number(e.target.value))} disabled={running} />
            <span className="unit">笔</span>
          </label>
          <label title="按保证金算：5% 配 5 倍杠杆，等于价格反向 1% 就触发">
            止损（保证金）
            <input type="number" value={stoploss} min={0.5} step={0.5} style={{ width: 70 }}
              onChange={(e) => setStoploss(Number(e.target.value))} disabled={running} />
            <span className="unit">%</span>
          </label>
          <label className="risk-trail">
            <input type="checkbox" checked={trailing} onChange={(e) => setTrailing(e.target.checked)}
              disabled={running} />
            移动止盈
            <input type="number" value={trailStart} min={0.5} step={0.5} style={{ width: 58 }}
              onChange={(e) => setTrailStart(Number(e.target.value))} disabled={running || !trailing} />
            <span className="unit">%起</span>
            <input type="number" value={trailGap} min={0.5} step={0.5} style={{ width: 58 }}
              onChange={(e) => setTrailGap(Number(e.target.value))} disabled={running || !trailing} />
            <span className="unit">%回撤</span>
          </label>
          <label title="按保证金算，0 到 30 分钟内达到这个收益就止盈">
            止盈≤30分
            <input type="number" value={tp0} min={0.5} step={0.5} style={{ width: 62 }}
              onChange={(e) => setTp0(Number(e.target.value))} disabled={running} />
            <span className="unit">%</span>
          </label>
          <label title="30 到 60 分钟这一档">
            30-60分
            <input type="number" value={tp30} min={0.5} step={0.5} style={{ width: 62 }}
              onChange={(e) => setTp30(Number(e.target.value))} disabled={running} />
            <span className="unit">%</span>
          </label>
          <label title="超过 60 分钟仍持仓的止盈线">
            60分以上
            <input type="number" value={tp60} min={0.5} step={0.5} style={{ width: 62 }}
              onChange={(e) => setTp60(Number(e.target.value))} disabled={running} />
            <span className="unit">%</span>
          </label>
          <label>
            <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} disabled={running} />
            只本地试跑（不向 OKX 下单）
          </label>
          <button className="jqbtn" onClick={() => setPicked(pairs)} disabled={running}>全选币种</button>
          <button className="jqbtn" disabled={running || screening}
            onClick={async () => {
              setScreening(true); setMsg('正在按成交额和盘口筛池，约 1 分钟…')
              try {
                const r = await botApi.screenPairs({
                  limit: 20, demo: !dryRun, min_turnover_usd: 8_000_000,
                  max_spread_bps: 8, min_depth_usd: 8_000, min_local_days: 60, require_local: true,
                })
                setPicked(r.pairs)
                const top = r.items.slice(0, 5).map((x) => `${x.pair.replace('/USDT:USDT', '')}`).join('、')
                setMsg(`筛出 ${r.pairs.length} 个：${top} 等。已自动勾选，点启动即生效`)
              } catch (e) {
                setMsg(String(e instanceof Error ? e.message : e))
              } finally { setScreening(false) }
            }}>
            {screening ? '筛池中…' : '按流动性选池'}
          </button>
          <button className="jqbtn" onClick={() => setPicked([])} disabled={running}>全不选</button>
        </div>

        {running && (
          <div className="jq-hint" style={{ marginBottom: 6 }}>
            运行中：实际生效 {(snap?.whitelist ?? []).length} 个币
            {(info.dropped ?? []).length
              ? `（已自动剔除 ${info.dropped.length} 个模拟盘没有的：${(info.dropped as string[]).join('、')}）` : ''}
          </div>
        )}
        <div className="pairgrid">
          {pairs.map((p) => (
            <label className="pairitem" key={p}>
              <input type="checkbox" checked={picked.includes(p)} disabled={running}
                onChange={() => setPicked((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p]))} />
              {p}
            </label>
          ))}
          {!pairs.length && <span className="empty">还没有本地交易对，先去数据页补</span>}
        </div>

        {msg && <div className="toast">{msg}</div>}
      </section>

      <section className="panel">
        <div className="panel-head"><h2>最近平仓</h2></div>
        <table className="jq-table">
          <thead>
            <tr><th>交易对</th><th>开仓</th><th>平仓</th><th>盈亏</th><th>收益率</th><th>离场原因</th></tr>
          </thead>
          <tbody>
            {(snap?.closed ?? []).map((t, i) => (
              <tr key={i}>
                <td>{t.pair}</td>
                <td>{t.open_rate}</td>
                <td>{t.close_rate}</td>
                <td className={pnlClass(t.profit_abs ?? 0)}>{(t.profit_abs ?? 0).toFixed(2)}</td>
                <td className={pnlClass(t.profit_pct ?? 0)}>{(t.profit_pct ?? 0).toFixed(2)}%</td>
                <td>{t.exit_reason}</td>
              </tr>
            ))}
            {!(snap?.closed ?? []).length && <tr><td colSpan={6} className="empty">还没有平仓记录</td></tr>}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>交易流水 · 开平仓永久保留</h2>
          <span className="jq-hint">
            共 {evPageData?.total ?? 0} 条 · 第 {(evPageData?.page ?? 0) + 1}/{evPageData?.pages ?? 1} 页
          </span>
        </div>
        <table className="jq-table">
          <thead>
            <tr><th>时间</th><th>动作</th><th>币种</th><th>价格</th><th>数量</th><th>保证金（USDT）</th><th>杠杆</th><th>盈亏（USDT）</th><th>收益率</th><th>原因</th></tr>
          </thead>
          <tbody>
            {(evPageData?.items ?? snap?.events ?? []).filter((e) => e.type === 'open' || e.type === 'close').map((e, i) => (
              <tr key={i}>
                <td>{e.ts ?? ''}</td>
                <td className={e.type === 'open' ? 'num-pos' : 'num-neg'}>
                  {e.type === 'open'
                    ? (e.side === 'short' ? '开仓卖出' : '开仓买入')
                    : (e.side === 'short' ? '平仓买入' : '平仓卖出')}
                </td>
                <td>{e.pair ?? '-'}</td>
                <td>{e.price ?? '-'}</td>
                <td>{e.amount ?? '-'}</td>
                <td>{e.stake ?? '-'}</td>
                <td>{e.leverage ?? '-'}</td>
                <td className={e.profit_abs ? pnlClass(e.profit_abs) : ''}>
                  {e.profit_abs === null || e.profit_abs === undefined ? '-' : e.profit_abs.toFixed(2)}
                </td>
                <td className={e.profit_pct ? pnlClass(e.profit_pct) : ''}>
                  {e.profit_pct === null || e.profit_pct === undefined ? '-' : `${e.profit_pct.toFixed(2)}%`}
                </td>
                <td>{e.reason ?? '-'}</td>
              </tr>
            ))}
            {!(evPageData?.items ?? snap?.events ?? []).length
              && <tr><td colSpan={10} className="empty">还没有交易流水</td></tr>}
          </tbody>
        </table>
        <div className="jq-params" style={{ marginTop: 10 }}>
          <button className="jqbtn" onClick={() => setEvPageNo(0)} disabled={(evPageData?.page ?? 0) === 0}>最新</button>
          <button className="jqbtn" onClick={() => setEvPageNo((p) => Math.max(0, p - 1))}
            disabled={(evPageData?.page ?? 0) === 0}>上一页</button>
          <button className="jqbtn" onClick={() => setEvPageNo((p) => Math.min((evPageData?.pages ?? 1) - 1, p + 1))}
            disabled={(evPageData?.page ?? 0) >= (evPageData?.pages ?? 1) - 1}>下一页</button>
          <span className="jq-hint">第 {(evPageData?.page ?? 0) + 1} / {evPageData?.pages ?? 1} 页，每页 10 条</span>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>机器人日志</h2>
          <div className="log-tools">
            {[50, 200, 500].map((n) => (
              <button key={n} className={`chipbtn ${logLimit === n ? 'on' : ''}`}
                onClick={() => { setLogLimit(n); setStuck(true) }}>{n} 行</button>
            ))}
            <button className={`chipbtn ${rawLog ? 'on' : ''}`} onClick={() => setRawLog(!rawLog)}>含心跳</button>
            <button className="jqbtn small" onClick={() => { setStuck(true); scrollLogToBottom() }}>跳到最新</button>
          </div>
        </div>
        <div className={`bot-log ${stuck ? '' : 'paused'}`} ref={logBox}
          onScroll={(e) => {
            const el = e.currentTarget
            setStuck(el.scrollHeight - el.scrollTop - el.clientHeight < 24)
          }}>
          {logLines.length
            ? logLines.map((row, i) => (
                <div key={i} className={`log-line ${row.level}`}>
                  {row.text.length > 600 ? `${row.text.slice(0, 600)} …（这一行 ${row.text.length} 字符，已截断）` : row.text}
                  {row.count > 1 && <span className="log-count">×{row.count}</span>}
                  {row.cont > 0 && <span className="log-count">+{row.cont} 行响应内容</span>}
                </div>
              ))
            : <div className="log-line mute">（暂无日志）</div>}
        </div>
      </section>
    </>
  )
}
