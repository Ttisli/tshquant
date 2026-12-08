import { useEffect, useMemo, useState } from 'react'
import Auth from './Auth'
import Data from './pages/Data'
import Market from './pages/Market'
import Settings from './pages/Settings'
import Workbench from './pages/Workbench'
import Dashboard from './pages/Dashboard'
import Logs from './pages/Logs'
import Strategies from './pages/Strategies'
import { LogLine, Status, Trade, api, auth, wsUrl } from './api'

type Tab = 'workbench' | 'dashboard' | 'strategies' | 'market' | 'data' | 'logs' | 'settings'

const TABS: { id: Tab; label: string }[] = [
  { id: 'workbench', label: '回测工作台' },
  { id: 'dashboard', label: '总览' },
  { id: 'strategies', label: '策略' },
  { id: 'market', label: '行情' },
  { id: 'data', label: '数据' },
  { id: 'logs', label: '日志' },
  { id: 'settings', label: '设置' },
]

export default function App() {
  const [authed, setAuthed] = useState(Boolean(auth.token))
  const [email, setEmail] = useState('')
  const [tab, setTab] = useState<Tab>('workbench')
  const [status, setStatus] = useState<Status | null>(null)
  const [trades, setTrades] = useState<Trade[]>([])
  const [live, setLive] = useState<LogLine[]>([])
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!authed) return
    api.me().then((u) => setEmail(u.email)).catch(() => setAuthed(false))
  }, [authed])

  useEffect(() => {
    if (!authed) return
    let stop = false
    const load = async () => {
      try {
        const [s, t] = await Promise.all([api.status(), api.trades()])
        if (!stop) { setStatus(s); setTrades(t); setError(null) }
      } catch (e) {
        if (!stop) setError(String(e instanceof Error ? e.message : e))
      }
    }
    load()
    const id = setInterval(load, 6000)

    let ws: WebSocket | null = null
    try {
      ws = new WebSocket(wsUrl())
      ws.onmessage = (ev) => {
        const data = JSON.parse(ev.data)
        if (data.type === 'tick') {
          setStatus(data.status)
          setLive(data.logs ?? [])
        }
      }
    } catch { /* ws 不可用时退回轮询 */ }

    return () => { stop = true; clearInterval(id); ws?.close() }
  }, [authed])

  const title = useMemo(() => TABS.find((t) => t.id === tab)?.label ?? '', [tab])

  if (!authed) return <Auth onDone={() => setAuthed(true)} />

  async function toggleEngine() {
    try {
      await (status?.running ? api.stop() : api.start())
      setStatus(await api.status())
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    }
  }

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">QuantLab</div>
        <nav>
          {TABS.map((t) => (
            <button key={t.id} className={tab === t.id ? 'nav on' : 'nav'} onClick={() => setTab(t.id)}>
              {t.label}
            </button>
          ))}
        </nav>
        <div className="side-foot">
          <div className="muted small">{email}</div>
          <button className="ghost small" onClick={() => setTab('settings')}>修改密码</button>
          <button className="ghost small" onClick={() => { auth.clear(); setAuthed(false) }}>退出</button>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <h1>{title}</h1>
          <div className="pills">
            <span className={status?.running ? 'pill on' : 'pill'}>{status?.running ? '引擎运行中' : '引擎已停止'}</span>
            <span className="pill">{status?.mode ?? '-'}</span>
            <span className="pill">权益 {status ? status.equity.toFixed(2) : '-'} U</span>
          </div>
          <button onClick={toggleEngine}>{status?.running ? '停止引擎' : '启动引擎'}</button>
        </header>

        {error && <div className="error">{error}</div>}
        {tab === 'dashboard' && <Dashboard status={status} trades={trades} />}
        {tab === 'strategies' && <Strategies />}
        {tab === 'logs' && <Logs live={live} />}
        {tab === 'market' && <Market pairs={status?.pairs ?? ['BTC/USDT:USDT']} />}
        {tab === 'data' && <Data />}
        {tab === 'workbench' && <Workbench />}
        {tab === 'settings' && <Settings />}
      </main>
    </div>
  )
}
