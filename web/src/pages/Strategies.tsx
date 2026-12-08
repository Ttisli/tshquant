import { useEffect, useState } from 'react'
import { FtStrategy, Param, Strategy, api } from '../api'

export default function Strategies() {
  const [items, setItems] = useState<Strategy[]>([])
  const [active, setActive] = useState('')
  const [draft, setDraft] = useState<Record<string, Record<string, number>>>({})
  const [msg, setMsg] = useState<string | null>(null)
  const [privateList, setPrivateList] = useState<FtStrategy[]>([])
  const [mineList, setMineList] = useState<FtStrategy[]>([])

  useEffect(() => {
    api.strategies().then((res) => {
      setItems(res.items)
      setPrivateList(res.freqtrade.private)
      setMineList(res.freqtrade.mine)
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

  const [editing, setEditing] = useState<{ scope: string; name: string } | null>(null)
  const [code, setCode] = useState('')
  const [dirty, setDirty] = useState(false)

  async function openEditor(scope: string, name: string) {
    try {
      const r = await api.strategySource(scope, name)
      setEditing({ scope, name })
      setCode(r.content)
      setDirty(false)
      setMsg(null)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  async function saveCode() {
    if (!editing) return
    try {
      const r = await api.saveStrategySource(editing.scope, editing.name, code)
      setDirty(false)
      setMsg(`已保存 ${editing.name}（${r.bytes} 字节），下次回测立即生效`)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  async function upload(file: File) {
    try {
      await api.uploadStrategy(file)
      setMsg(`已上传 ${file.name}，只存在你自己的目录里`)
      const res = await api.strategies()
      setMineList(res.freqtrade.mine)
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  return (
    <>
      {msg && <div className="toast">{msg}</div>}
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>我的 freqtrade 策略</h2>
            <p className="muted">私有策略只在服务器本机保存，不进仓库、不公开；上传的策略只存在你自己的目录。</p>
          </div>
          <label className="upload">
            上传策略
            <input type="file" accept=".py" onChange={(e) => e.target.files && upload(e.target.files[0])} />
          </label>
        </div>
        <table>
          <thead><tr><th>策略类</th><th>文件</th><th>周期</th><th>大小</th><th></th></tr></thead>
          <tbody>
            {[...privateList.map((s) => ({ ...s, scope: '私有', key: 'private' })),
              ...mineList.map((s) => ({ ...s, scope: '上传', key: 'mine' }))].map((s) => (
              <tr key={s.key + s.file}>
                <td>{s.class} <span className="pill">{s.scope}</span></td>
                <td>{s.file}</td>
                <td>{s.timeframe}</td>
                <td>{s.bytes} B</td>
                <td><button className="ghost small" onClick={() => openEditor(s.key, s.file)}>编辑源码</button></td>
              </tr>
            ))}
            {!privateList.length && !mineList.length && <tr><td colSpan={4} className="empty">还没有策略文件</td></tr>}
          </tbody>
        </table>
      </section>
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

      {editing && (
        <section className="panel">
          <div className="panel-head">
            <h2>源码编辑 · {editing.name} {dirty && <span className="pill">未保存</span>}</h2>
            <div className="row">
              <button className="ghost" onClick={() => { setEditing(null); setDirty(false) }}>关闭</button>
              <button onClick={saveCode}>保存</button>
            </div>
          </div>
          <p className="muted">保存前会做语法编译检查，语法错会直接拒绝并告诉你哪一行；保存后网页回测立即用新代码。</p>
          <textarea
            className="code"
            spellCheck={false}
            value={code}
            onChange={(e) => { setCode(e.target.value); setDirty(true) }}
          />
        </section>
      )}
    </>
  )
}
