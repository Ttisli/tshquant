import { useEffect, useState } from 'react'
import { Param, Strategy, api } from '../api'

export default function Strategies() {
  const [items, setItems] = useState<Strategy[]>([])
  const [active, setActive] = useState('')
  const [draft, setDraft] = useState<Record<string, Record<string, number>>>({})
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    api.strategies().then((res) => {
      setItems(res.items)
      setActive(res.active)
      const d: Record<string, Record<string, number>> = {}
      res.items.forEach((s) => {
        d[s.id] = Object.fromEntries(s.params.map((p) => [p.key, Number(p.value)]))
      })
      setDraft(d)
    })
  }, [])

  async function save(id: string) {
    try {
      const updated = await api.saveParams(id, draft[id])
      setItems(items.map((s) => (s.id === id ? updated : s)))
      setMsg(`${updated.name} 参数已保存`)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  return (
    <>
      {msg && <div className="toast">{msg}</div>}
      {items.map((s) => (
        <section className="panel" key={s.id}>
          <div className="panel-head">
            <div>
              <h2>{s.name} {s.id === active && <span className="pill on">运行中</span>}</h2>
              <p className="muted">{s.summary}</p>
              <div className="tags">
                <span className="pill">{s.timeframe}</span>
                <span className="pill">{s.side}</span>
                {s.tags.map((t) => <span className="pill" key={t}>{t}</span>)}
              </div>
            </div>
            <button onClick={() => save(s.id)}>保存参数</button>
          </div>
          <div className="params">
            {s.params.map((p: Param) => (
              <label key={p.key} className="param">
                <span>{p.label}</span>
                <input
                  type="number"
                  value={draft[s.id]?.[p.key] ?? Number(p.value)}
                  min={p.min ?? undefined}
                  max={p.max ?? undefined}
                  step={p.step ?? 'any'}
                  onChange={(e) =>
                    setDraft({ ...draft, [s.id]: { ...draft[s.id], [p.key]: Number(e.target.value) } })
                  }
                />
              </label>
            ))}
          </div>
        </section>
      ))}
    </>
  )
}
