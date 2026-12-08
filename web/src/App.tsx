import { useEffect, useState } from 'react'
import Auth from './Auth'
import Bot from './pages/Bot'
import Dashboard from './pages/Dashboard'
import Data from './pages/Data'
import Logs from './pages/Logs'
import Market from './pages/Market'
import Settings from './pages/Settings'
import Strategies from './pages/Strategies'
import Workbench from './pages/Workbench'
import { LogLine, Status, Trade, api, auth, wsUrl } from './api'

type Tab = 'workbench' | 'bot' | 'dashboard' | 'market' | 'data' | 'strategies' | 'logs' | 'settings'

const TABS: { id: Tab; label: string }[] = [
  { id: 'workbench', label: '回测工作台' },
  { id: 'bot', label: '交易机器人' },
  { id: 'dashboard', label: '实盘总览' },
  { id: 'market', label: '行情' },
  { id: 'data', label: '数据' },
  { id: 'strategies', label: '策略管理' },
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
        if (data.type === 'tick') { setStatus(data.status); setLive(data.logs ?? []) }
      }
    } catch { /* 轮询兜底 */ }
    return () => { stop = true; clearInterval(id); ws?.close() }
  }, [authed])

  if (!authed) return <Auth onDone={() => setAuthed(true)} />

  async function toggleEngine() {
    try {
      await (status?.running ? api.stop() : api.start())
      setStatus(await api.status())
    } catch (e) { setError(String(e instanceof Error ? e.message : e)) }
  }

  return (
    <div>
      <header className="topbar">
        <div className="brand">QuantLab</div>
        <nav className="topnav">
          <span>量化研究平台</span><span>策略回测</span><span>实盘监控</span><span>数据字典</span>
        </nav>
        <div className="spacer" />
        <span className={status?.running ? 'pill on' : 'pill'} style={{ background: '#22304a', color: '#c7d2e0', border: 0 }}>
          {status?.running ? '引擎运行中' : '引擎已停止'}
        </span>
        <button className="jqbtn" onClick={toggleEngine} style={{ marginRight: 10 }}>
          {status?.running ? '停止引擎' : '启动引擎'}
        </button>
        <span style={{ color: '#c7d2e0', fontSize: 12.5 }}>{email}</span>
        <div className="avatar" onClick={() => { auth.clear(); setAuthed(false) }} title="退出登录">
          {(email || 'A')[0].toUpperCase()}
        </div>
      </header>

      <div className="tabs">
        {TABS.map((t) => (
          <button key={t.id} className={tab === t.id ? 'on' : ''} onClick={() => setTab(t.id)}>{t.label}</button>
        ))}
      </div>

      {error && <div className="error">{error}</div>}

      {tab === 'workbench' ? <Workbench /> : (
        <div className="page">
          {tab === 'bot' && <Bot />}
        {tab === 'dashboard' && <Dashboard status={status} trades={trades} />}
          {tab === 'market' && <Market pairs={status?.pairs ?? ['BTC/USDT:USDT']} />}
          {tab === 'data' && <Data />}
          {tab === 'strategies' && <Strategies />}
          {tab === 'logs' && <Logs live={live} />}
          {tab === 'settings' && <Settings />}
        </div>
      )}
    </div>
  )
}
