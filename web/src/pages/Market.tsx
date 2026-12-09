import { useEffect, useRef, useState } from 'react'
import TVChart from '../TVChart'
import { request } from '../api'

type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

export default function Market({ pairs }: { pairs: string[] }) {
  const [pair, setPair] = useState(pairs[0] ?? 'BTC/USDT:USDT')
  const [limit, setLimit] = useState(300)
  const [bar, setBar] = useState('5m')
  const [source, setSource] = useState<'live' | 'local'>('live')
  const [auto, setAuto] = useState(true)
  const [bars, setBars] = useState<Bar[]>([])
  const [meta, setMeta] = useState<{ source: string; warning?: string } | null>(null)
  const [updated, setUpdated] = useState<string>('')
  const [error, setError] = useState<string | null>(null)
  const timer = useRef<number | null>(null)

  // full=true 时按当前 limit 拉满历史；定时刷新只取最近 300 根并接到已有序列尾部
  const load = async (full = false) => {
    try {
      const q = full ? limit : Math.min(limit, 300)
      const r = await request<{ pair: string; bars: Bar[]; source: string; warning?: string }>(
        `/api/candles?pair=${encodeURIComponent(pair)}&limit=${q}&source=${source}&bar=${bar}`,
      )
      setBars((prev) => {
        if (full || !prev.length) return r.bars
        const firstNew = r.bars.length ? r.bars[0].t : ''
        const kept = prev.filter((b) => b.t < firstNew)
        return [...kept, ...r.bars]
      })
      setMeta({ source: r.source, warning: r.warning })
      setUpdated(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
      setError(null)
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }

  useEffect(() => {
    load(true)
    if (timer.current) window.clearInterval(timer.current)
    if (auto) timer.current = window.setInterval(() => load(false), 10000)
    return () => { if (timer.current) window.clearInterval(timer.current) }
  }, [pair, limit, source, auto, bar])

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
          <select value={bar} onChange={(e) => setBar(e.target.value)}>
            <option value="5m">5 分钟</option>
            <option value="15m">15 分钟</option>
            <option value="1h">1 小时</option>
            <option value="4h">4 小时</option>
            <option value="1d">日线</option>
          </select>
          <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            <option value={300}>300根</option>
            <option value={800}>800根</option>
            <option value={1500}>1500根</option>
          </select>
          <select value={source} onChange={(e) => setSource(e.target.value as 'live' | 'local')}>
            <option value="live">OKX 实时</option>
            <option value="local">本地数据</option>
          </select>
          <button className={auto ? '' : 'ghost'} onClick={() => setAuto(!auto)}>
            {auto ? '10 秒刷新' : '已暂停'}
          </button>
          <button className="ghost" onClick={() => load(true)}>刷新</button>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {meta?.warning && <div className="toast">实时接口异常，已回落本地：{meta.warning}</div>}
      <TVChart bars={bars} height={470} resetKey={`${pair}|${bar}|${source}|${limit}`} />
    </section>
  )
}
