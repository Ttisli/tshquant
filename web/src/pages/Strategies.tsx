import { useEffect, useState } from 'react'
import { FtStrategy, api } from '../api'
import StrategyStudio from '../StrategyStudio'

export default function Strategies({ onOpenWorkbench }: { onOpenWorkbench?: () => void }) {
  const [active, setActive] = useState<string | null>(null)
  const [running, setRunning] = useState(false)
  const [newName, setNewName] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  const [privateList, setPrivateList] = useState<FtStrategy[]>([])
  const [mineList, setMineList] = useState<FtStrategy[]>([])

  useEffect(() => {
    reload()
  }, [])

  function reload() {
    api.strategies().then((res) => {
      setPrivateList(res.freqtrade.private)
      setMineList(res.freqtrade.mine)
      setActive(res.active)
      setRunning(res.running)
    }).catch(() => undefined)
  }

  async function create() {
    const name = newName.trim()
    if (!name) { setMsg('先起个策略名'); return }
    try {
      const r = await api.createStrategy(name, 'mine')
      setMsg(`已新建 ${r.file}，骨架代码可以直接改`)
      setNewName('')
      reload()
      setEditing({ scope: 'mine', name: r.file })
      setCode(r.content)
      setDirty(false)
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

  async function remove(scope: 'private' | 'mine', cls: string, file: string) {
    const label = scope === 'private' ? '私有策略' : '上传的策略'
    if (!window.confirm(`删除${label} ${file}？文件会从服务器上删掉，不能恢复。`)) return
    try {
      await api.deleteStrategy(scope, file)
      setMsg(`已删除 ${file}`)
      reload()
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

  if (editing) {
    return (
      <StrategyStudio
        scope={editing.scope}
        name={editing.name}
        onClose={() => { setEditing(null); setDirty(false); reload() }}
        onSaved={reload}
        onOpenWorkbench={onOpenWorkbench}
      />
    )
  }

  return (
    <>
      {msg && <div className="toast">{msg}</div>}
      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>我的 freqtrade 策略</h2>
            <p className="muted">新建或上传的策略都存在你自己的目录，回测和实盘用的是同一份代码。私有策略只在服务器本机保存，不进仓库。</p>
          </div>
          <div className="head-actions">
            <input placeholder="新策略名，如 MY_EMA" value={newName}
              onChange={(e) => setNewName(e.target.value)} />
            <button className="jqbtn primary" onClick={create}>新建策略</button>
            <label className="upload jqbtn">
              上传 .py 文件
              <input type="file" accept=".py" onChange={(e) => e.target.files && upload(e.target.files[0])} />
            </label>
          </div>
        </div>
        <table className="jq-table">
          <thead><tr><th>策略类</th><th>文件</th><th>周期</th><th>大小</th><th className="act">操作</th></tr></thead>
          <tbody>
            {[...privateList.map((s) => ({ ...s, scope: '私有', key: 'private' })),
              ...mineList.map((s) => ({ ...s, scope: '上传', key: 'mine' }))].map((s) => (
              <tr key={s.key + s.file}>
                <td>{s.class} <span className="pill">{s.scope}</span>
                  {s.class === active && <span className="pill on">{running ? '实盘运行中' : '已选择'}</span>}</td>
                <td>{s.file}</td>
                <td>{s.timeframe}</td>
                <td className="mono">{s.bytes} B</td>
                <td className="act">
                  <button className="ghost small" onClick={() => openEditor(s.key, s.file)}>编辑源码</button>
                  <button className="ghost small danger" disabled={s.class === active && running}
                    title={s.class === active && running ? '正在实盘运行，先停止机器人' : '删除这个策略文件'}
                    onClick={() => remove(s.key as 'private' | 'mine', s.class, s.file)}>删除</button>
                </td>
              </tr>
            ))}
            {!privateList.length && !mineList.length && <tr><td colSpan={5} className="empty">还没有策略文件</td></tr>}
          </tbody>
        </table>
      </section>
</>
  )
}
