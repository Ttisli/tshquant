import { useEffect, useState } from 'react'
import Auth from './Auth'
import Bot from './pages/Bot'
import Data from './pages/Data'
import Logs from './pages/Logs'
import Market from './pages/Market'
import Settings from './pages/Settings'
import Strategies from './pages/Strategies'
import Workbench from './pages/Workbench'
import { BotSnapshot, LogLine, Status, api, auth, botApi, wsUrl } from './api'
import { subscribeJob } from './jobSync'

type Tab = 'workbench' | 'bot' | 'market' | 'data' | 'strategies' | 'logs' | 'settings'

const TABS: { id: Tab; label: string }[] = [
  { id: 'workbench', label: '回测工作台' },
  { id: 'bot', label: '交易机器人' },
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
  const [live, setLive] = useState<LogLine[]>([])
  const [error, setError] = useState<string | null>(null)
  const [bot, setBot] = useState<BotSnapshot | null>(null)
  const [btJob, setBtJob] = useState<{ id: string; status: string; strategy?: string } | null>(null)

  useEffect(() => {
    if (!authed) return
    api.me().then((u) => setEmail(u.email)).catch(() => setAuthed(false))
  }, [authed])

  useEffect(() => {
    if (!authed) return
    let stop = false
    const load = async () => {
      try {
        const s = await api.status()
        if (!stop) { setStatus(s); setError(null) }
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

  useEffect(() => {
    if (!authed) return
    const tick = () => botApi.status().then(setBot).catch(() => undefined)
    tick()
    const id = window.setInterval(tick, 6000)
    return () => window.clearInterval(id)
  }, [authed])

  // 回测任务只有一个池子：不管从策略管理还是工作台提交，顶栏都显示同一个
  useEffect(() => {
    if (!authed) return
    let stop = false
    const tick = async () => {
      try {
        const list = await api.backtestJobs()
        if (stop) return
        const active = list.find((j) => j.status === 'running' || j.status === 'queued') ?? null
        setBtJob(active ? {
          id: String(active.id), status: String(active.status),
          strategy: String((active.request as any)?.strategy ?? ''),
        } : null)
      } catch { /* 忽略 */ }
    }
    tick()
    const id = window.setInterval(tick, 8000)
    // 刚提交的任务不用等下一轮轮询
    const off = subscribeJob(() => { window.setTimeout(tick, 800) })
    return () => { stop = true; window.clearInterval(id); off() }
  }, [authed])

  if (!authed) return <Auth onDone={() => setAuthed(true)} />

  return (
    <div>
      <header className="topbar">
        <div className="brand">QuantLab</div>
        <nav className="topnav">
          <span className="nav-on">量化交易终端</span>
        </nav>
        <div className="spacer" />
        {btJob && (
          <button className="pill backtest-pill" onClick={() => setTab('workbench')}
            title="回测任务（策略管理和回测工作台共用）">
            {btJob.status === 'queued' ? '回测排队' : '回测中'}
            <span className="pill-strategy"> · {btJob.strategy}</span>
          </button>
        )}
        <span className={bot?.running ? 'pill on' : 'pill'}
          style={{ background: bot?.running ? '#1f6f4a' : '#22304a', color: '#dbe6f2', border: 0 }}
          title="交易机器人：跑你选的策略，在 OKX 模拟盘真实下单">
          {bot?.running
            ? <>机器人运行中<span className="pill-strategy"> · {bot.info?.strategy ?? ''}</span></>
            : '机器人未运行'}
        </span>
        <button className="jqbtn" style={{ marginRight: 8 }}
          onClick={async () => { await botApi.stop().catch(() => undefined); setTab('bot'); setBot(await botApi.status().catch(() => null)) }}
          disabled={!bot?.running} title="停止交易机器人（会撤掉未成交挂单）">停止机器人</button>

        <span className="whoami" style={{ color: '#c7d2e0', fontSize: 12.5 }}>{email}</span>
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
          {tab === 'market' && <Market pairs={status?.pairs ?? ['BTC/USDT:USDT']} />}
          {tab === 'data' && <Data />}
          {tab === 'strategies' && <Strategies onOpenWorkbench={() => setTab('workbench')} />}
          {tab === 'logs' && <Logs live={live} />}
          {tab === 'settings' && <Settings onOpenBot={() => setTab('bot')} />}
        </div>
      )}
    </div>
  )
}
