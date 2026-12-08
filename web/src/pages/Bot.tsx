import { useEffect, useMemo, useRef, useState } from 'react'
import { api, botApi, type BotSnapshot, type BotStrategy } from '../api'

const JOB_KEY = 'qlab_bot_state'

export default function Bot() {
  const [snap, setSnap] = useState<BotSnapshot | null>(null)
  const [strategies, setStrategies] = useState<BotStrategy[]>([])
  const [strategy, setStrategy] = useState('')
  const [pairs, setPairs] = useState<string[]>([])
  const [picked, setPicked] = useState<string[]>([])
  const [stake, setStake] = useState(150)
  const [maxOpen, setMaxOpen] = useState(10)
  const [dryRun, setDryRun] = useState(false)
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [logPageData, setLogPageData] = useState<{ lines: string[]; total: number; page: number; pages: number } | null>(null)
  const [logPageNo, setLogPageNo] = useState(0)
  const [evPageData, setEvPageData] = useState<{ items: import('../api').BotEvent[]; total: number; page: number; pages: number } | null>(null)
  const [evPageNo, setEvPageNo] = useState(0)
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
    const tick = () => botApi.status().then(setSnap).catch(() => undefined)
    tick()
    timer.current = window.setInterval(tick, 5000)
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [])

  useEffect(() => {
    botApi.logPage(logPageNo).then(setLogPageData).catch(() => undefined)
  }, [logPageNo, snap?.log?.length])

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
        stake, max_open: maxOpen, dry_run: dryRun })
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
  const pnlClass = (v: number) => (v >= 0 ? 'num-pos' : 'num-neg')

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <h2>交易机器人 · {running ? `运行中（${info.strategy}）` : '未运行'}</h2>
          <div className="row">
            <span className={`jq-chip ${running ? 'on' : ''}`}>
              {running ? (info.dry_run ? '本地试跑' : 'OKX 模拟盘') : '停止'}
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
            <input type="number" value={stake} min={10} step={10} style={{ width: 90 }}
              onChange={(e) => setStake(Number(e.target.value))} disabled={running} />U
          </label>
          <label>最多持仓
            <input type="number" value={maxOpen} min={1} max={30} style={{ width: 70 }}
              onChange={(e) => setMaxOpen(Number(e.target.value))} disabled={running} />
          </label>
          <label>
            <input type="checkbox" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} disabled={running} />
            只本地试跑（不向 OKX 下单）
          </label>
          <button className="jqbtn" onClick={() => setPicked(pairs)} disabled={running}>全选币种</button>
          <button className="jqbtn" onClick={() => setPicked([])} disabled={running}>全不选</button>
        </div>

        {running && (
          <div className="jq-hint" style={{ marginBottom: 6 }}>
            运行中：实际生效 {(snap?.whitelist ?? []).length} 个币
            {info.pairs && info.pairs.length !== (snap?.whitelist ?? []).length
              ? `（启动时选了 ${info.pairs.length} 个，不支持的已被交易所剔除）` : ''}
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
        <div className="jq-metrics">
          <div className="jq-metric"><span>运行状态</span><b>{running ? '运行中' : '停止'}</b></div>
          <div className="jq-metric"><span>策略</span><b>{info.strategy ?? '-'}</b></div>
          <div className="jq-metric"><span>持仓数</span><b>{(snap?.open_trades ?? []).length} / {info.max_open ?? '-'}</b></div>
          <div className="jq-metric"><span>浮动盈亏</span>
            <b className={pnlClass(totalOpen)}>{totalOpen.toFixed(2)} U</b></div>
          <div className="jq-metric"><span>已平仓盈亏</span>
            <b className={pnlClass(Number(profit.profit_closed_abs ?? 0))}>
              {Number(profit.profit_closed_abs ?? 0).toFixed(2)} U</b></div>
          <div className="jq-metric"><span>总盈亏</span>
            <b className={pnlClass(Number(profit.profit_all_abs ?? 0))}>
              {Number(profit.profit_all_abs ?? 0).toFixed(2)} U（{Number(profit.profit_all_pct ?? 0).toFixed(2)}%）</b></div>
          <div className="jq-metric"><span>成交笔数</span><b>{profit.closed_trades ?? 0}</b></div>
          <div className="jq-metric"><span>胜率</span><b>{profit.winrate ?? 0}%</b></div>
          <div className="jq-metric"><span>账户可用</span>
            <b>{snap?.balance && 'available' in snap.balance
              ? `${(snap.balance as any).available ?? 0} U` : '-'}</b></div>
          <div className="jq-metric"><span>每笔保证金</span><b>{info.stake ?? '-'} U</b></div>
          <div className="jq-metric"><span>币种数</span><b>{(info.pairs ?? []).length || '-'}</b></div>
        </div>

        <table className="jq-table">
          <thead>
            <tr><th>持仓</th><th>开仓价</th><th>现价</th><th>保证金</th><th>杠杆</th><th>浮动盈亏</th><th>收益率</th><th>开仓时间</th></tr>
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
            <tr><th>时间</th><th>动作</th><th>币种</th><th>价格</th><th>数量</th><th>保证金</th><th>杠杆</th><th>盈亏</th><th>收益率</th><th>原因</th></tr>
          </thead>
          <tbody>
            {(evPageData?.items ?? snap?.events ?? []).map((e, i) => (
              <tr key={i}>
                <td>{e.ts ?? ''}</td>
                <td className={e.type === 'open' ? 'num-pos' : e.type === 'close' ? 'num-neg' : ''}>
                  {e.type === 'open' ? '开仓买入' : e.type === 'close' ? '平仓卖出'
                    : e.type === 'start' ? '启动' : '停止'}
                </td>
                <td>{e.pair ?? (e.type === 'start' ? `${e.strategy} · ${e.pairs} 币` : e.strategy ?? '-')}</td>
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
                <td>{e.reason ?? (e.mode ?? '')}</td>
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
          <span className="jq-hint">第 {(evPageData?.page ?? 0) + 1} / {evPageData?.pages ?? 1} 页，每页 20 条</span>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>机器人日志</h2>
          <span className="jq-hint">
            共 {(logPageData?.total ?? 0).toLocaleString()} 行 · 第 {(logPageData?.page ?? 0) + 1}/{logPageData?.pages ?? 1} 页
          </span>
        </div>
        <pre className="jq-log">{((logPageData?.lines ?? snap?.log ?? []).join('\n')) || '（暂无日志）'}</pre>
        <div className="jq-params" style={{ marginTop: 10 }}>
          <button className="jqbtn" onClick={() => setLogPageNo(0)} disabled={(logPageData?.page ?? 0) === 0}>最新</button>
          <button className="jqbtn" onClick={() => setLogPageNo((p) => Math.max(0, p - 1))}
            disabled={(logPageData?.page ?? 0) === 0}>上一页</button>
          <button className="jqbtn" onClick={() => setLogPageNo((p) => Math.min((logPageData?.pages ?? 1) - 1, p + 1))}
            disabled={(logPageData?.page ?? 0) >= (logPageData?.pages ?? 1) - 1}>下一页</button>
          <span className="jq-hint">page 0 是最新一页，往右翻是更早的日志</span>
        </div>
      </section>
    </>
  )
}
