import { useEffect, useRef, useState } from 'react'
import Candles from '../Candles'
import { request } from '../api'

type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

export default function Market({ pairs }: { pairs: string[] }) {
  const [pair, setPair] = useState(pairs[0] ?? 'BTC/USDT:USDT')
  const [limit, setLimit] = useState(240)
  const [source, setSource] = useState<'live' | 'local'>('live')
  const [auto, setAuto] = useState(true)
  const [bars, setBars] = useState<Bar[]>([])
  const [meta, setMeta] = useState<{ source: string; warning?: string } | null>(null)
  const [updated, setUpdated] = useState<string>('')
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<number | null>(null)

  const load = async () => {
    try {
      const r = await request<{ pair: string; bars: Bar[]; source: string; warning?: string }>(
        `/api/candles?pair=${encodeURIComponent(pair)}&limit=${limit}&source=${source}`,
      )
      setBars(r.bars)
      setMeta({ source: r.source, warning: r.warning })
      setUpdated(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
      setError(null)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }

  useEffect(() => {
    load()
    if (timer.current) window.clearInterval(timer.current)
    if (auto) timer.current = window.setInterval(load, 5000)
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [pair, limit, source, auto])

  const last = bars[bars.length - 1]
  const prev = bars[bars.length - 2]
  const chg = last && prev ? ((last.c - prev.c) / prev.c) * 100 : 0

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>行情 · {pair} {source === 'live' && <span className="pill on">实时</span>}</h2>
        <div className="row">
          <select value={pair} onChange={(e) => setPair(e.target.value)}>
            {pairs.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            <option value={120}>120根</option>
            <option value={240}>240根</option>
            <option value={480}>480根</option>
          </select>
          <select value={source} onChange={(e) => setSource(e.target.value as 'live' | 'local')}>
            <option value="live">OKX 实时</option>
            <option value="local">本地数据</option>
          </select>
          <button className={auto ? '' : 'ghost'} onClick={() => setAuto(!auto)}>
            {auto ? '自动刷新中' : '已暂停'}
          </button>
          <button className="ghost" onClick={load}>刷新</button>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {meta?.warning && <div className="toast">实时接口异常，已回落本地：{meta.warning}</div>}
      {last && (
        <div className="stats-row">
          <span>收 <b className={chg >= 0 ? 'up' : 'down'}>{last.c}</b> ({chg.toFixed(2)}%)</span>
          <span>高 <b>{last.h}</b></span>
          <span>低 <b>{last.l}</b></span>
          <span>量 <b>{last.v.toFixed(0)}</b></span>
          <span>K线 {last.t}</span>
          <span className="muted">更新于 {updated} · 来源 {meta?.source}</span>
        </div>
      )}
      <Candles bars={bars} />
    </section>
  )
}
