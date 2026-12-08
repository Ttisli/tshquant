import { useEffect, useState } from 'react'
import { request } from '../api'

type Config = Record<string, string | number | boolean>

const TRADING = [
  ['mode', '运行模式（paper / okx_demo / okx_live）'],
  ['equity_usdt', '本金 U'],
  ['margin_per_trade', '每笔保证金 U'],
  ['leverage', '杠杆'],
  ['max_open_trades', '最大持仓数'],
  ['stoploss', '止损比例'],
  ['trailing_start', '移动止盈启动'],
  ['trailing_gap', '移动止盈回撤'],
  ['trend_ema', '趋势均线周期'],
  ['poll_seconds', '轮询间隔秒'],
] as const

const BROKER = [
  ['okx_demo', 'OKX 模拟盘（true/false）'],
  ['okx_proxy', '代理地址'],
  ['okx_api_key', 'API Key'],
  ['okx_api_secret', 'API Secret'],
  ['okx_api_passphrase', 'API Passphrase'],
] as const

function PasswordForm() {
  const [oldPwd, setOld] = useState('')
  const [newPwd, setNew] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    try {
      await request('/api/auth/password', { method: 'POST', body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }) })
      setMsg('密码已修改，下次登录用新密码')
      setOld(''); setNew('')
    } catch (err) {
      setMsg(String(err instanceof Error ? err.message : err))
    }
  }
  return (
    <section className="panel">
      <h2>修改密码</h2>
      {msg && <div className="toast">{msg}</div>}
      <form className="row" onSubmit={submit}>
        <input type="password" placeholder="原密码" value={oldPwd} onChange={(e) => setOld(e.target.value)} required />
        <input type="password" placeholder="新密码（至少6位）" value={newPwd} onChange={(e) => setNew(e.target.value)} required minLength={6} />
        <button>保存新密码</button>
      </form>
    </section>
  )
}

export default function Settings() {
  const [cfg, setCfg] = useState<Config | null>(null)
  const [draft, setDraft] = useState<Config>({})
  const [msg, setMsg] = useState<string | null>(null)

  useEffect(() => {
    request<Config>('/api/config').then((c) => { setCfg(c); setDraft(c) }).catch(() => undefined)
  }, [])

  async function save() {
    try {
      const updated = await request<Config>('/api/config', { method: 'PUT', body: JSON.stringify(draft) })
      setCfg(updated)
      setDraft(updated)
      setMsg('配置已保存并即时生效')
    } catch (e) {
      setMsg(String(e instanceof Error ? e.message : e))
    }
  }

  if (!cfg) return <div className="empty">加载中…</div>

  const render = (rows: readonly (readonly [string, string])[]) => (
    <div className="params">
      {rows.map(([key, label]) => (
        <label className="param" key={key}>
          <span>{label}</span>
          {typeof cfg[key] === 'boolean' ? (
            <select value={String(draft[key])} onChange={(e) => setDraft({ ...draft, [key]: e.target.value === 'true' })}>
              <option value="true">true</option>
              <option value="false">false</option>
            </select>
          ) : (
            <input
              value={String(draft[key] ?? '')}
              onChange={(e) => {
                const raw = e.target.value
                const numeric = typeof cfg[key] === 'number' && raw !== '' && !Number.isNaN(Number(raw))
                setDraft({ ...draft, [key]: numeric ? Number(raw) : raw })
              }}
            />
          )}
        </label>
      ))}
    </div>
  )

  return (
    <>
      {msg && <div className="toast">{msg}</div>}
      <PasswordForm />
      <section className="panel">
        <div className="panel-head"><h2>交易与机器人</h2><button onClick={save}>保存并生效</button></div>
        {render(TRADING)}
      </section>
      <section className="panel">
        <div className="panel-head"><h2>桥接 / 交易所</h2><button onClick={save}>保存并生效</button></div>
        <p className="muted">密钥保存后只回显后四位，留空或保持 ****** 表示不修改。</p>
        {render(BROKER)}
      </section>
    </>
  )
}
