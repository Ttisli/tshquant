import { useEffect, useState } from 'react'
import Candles from '../Candles'
import { request } from '../api'

type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

export default function Market({ pairs }: { pairs: string[] }) {
  const [pair, setPair] = useState(pairs[0] ?? 'BTC/USDT:USDT')
  const [limit, setLimit] = useState(240)
  const [bars, setBars] = useState<Bar[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setError(null)
    request<{ pair: string; bars: Bar[] }>(`/api/candles?pair=${encodeURIComponent(pair)}&limit=${limit}`)
      .then((r) => setBars(r.bars))
      .catch((e) => setError(String(e.message ?? e)))
  }, [pair, limit])

  const last = bars[bars.length - 1]

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>行情 · {pair}</h2>
        <div className="row">
          <select value={pair} onChange={(e) => setPair(e.target.value)}>
            {pairs.map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}>
            <option value={120}>最近120根</option>
            <option value={240}>最近240根</option>
            <option value={480}>最近480根</option>
          </select>
        </div>
      </div>
      {error && <div className="error">{error}</div>}
      {last && (
        <div className="stats-row">
          <span>收 <b>{last.c}</b></span>
          <span>高 <b>{last.h}</b></span>
          <span>低 <b>{last.l}</b></span>
          <span>量 <b>{last.v}</b></span>
          <span>时间 {last.t}</span>
        </div>
      )}
      <Candles bars={bars} />
    </section>
  )
}
