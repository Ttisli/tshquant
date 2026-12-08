import { useEffect, useState } from 'react'
import { request } from '../api'

type Dataset = { name: string; path: string; rows: number; start: string; end: string; size_mb: number }

export default function Data() {
  const [items, setItems] = useState<Dataset[]>([])
  const [pair, setPair] = useState('BTC/USDT:USDT')
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = () => request<Dataset[]>('/api/datasets').then(setItems).catch(() => undefined)

  useEffect(() => { load() }, [])

  async function download() {
    setBusy(true)
    setMsg(null)
    try {
      const r = await request<{ rows: number; file?: string; error?: string }>(
        `/api/datasets/download?pair=${encodeURIComponent(pair)}&start=2025-01-01&end=2026-12-07`,
        { method: 'POST' },
      )
      setMsg(r.error ? `失败：${r.error}` : `已下载 ${r.rows} 根 -> ${r.file}`)
      load()
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const total = items.reduce((a, d) => a + d.rows, 0)

  return (
    <>
      <section className="panel">
        <div className="panel-head">
          <h2>本地K线 · {items.length} 个数据集 / {total.toLocaleString()} 根</h2>
          <div className="row">
            <select value={pair} onChange={(e) => setPair(e.target.value)}>
              {['BTC/USDT:USDT', 'ETH/USDT:USDT', 'SOL/USDT:USDT', 'XRP/USDT:USDT', 'DOGE/USDT:USDT'].map((p) => (
                <option key={p} value={p}>{p}</option>
              ))}
            </select>
            <button onClick={download} disabled={busy}>{busy ? '下载中…' : '从 OKX 补数据'}</button>
          </div>
        </div>
        {msg && <div className="toast">{msg}</div>}
        <table>
          <thead><tr><th>文件</th><th>根数</th><th>起</th><th>止</th><th>大小</th></tr></thead>
          <tbody>
            {items.map((d) => (
              <tr key={d.path}>
                <td>{d.name}</td>
                <td>{d.rows.toLocaleString()}</td>
                <td>{d.start}</td>
                <td>{d.end}</td>
                <td>{d.size_mb} MB</td>
              </tr>
            ))}
            {!items.length && <tr><td colSpan={5} className="empty">data/ 目录里还没有数据</td></tr>}
          </tbody>
        </table>
      </section>
    </>
  )
}
