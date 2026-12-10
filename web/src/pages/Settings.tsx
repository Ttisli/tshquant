import { useEffect, useRef, useState } from 'react'
import { request } from '../api'

type Config = Record<string, string | number | boolean>

const BROKER = [
  ['okx_demo', 'OKX 模拟盘'],
  ['okx_proxy', '代理地址'],
  ['okx_api_key', 'API Key'],
  ['okx_api_secret', 'API Secret'],
  ['okx_api_passphrase', 'API Passphrase'],
] as const

/** 带标签的输入格子：标签在上，提示在下，输入占满整格 */
function Field({ label, hint, inline, children }: {
  label: string; hint?: string; inline?: boolean; children: React.ReactNode
}) {
  return (
    <label className="set-field">
      <span className="set-label">
        {label}
        {hint && inline && <em className="set-hint-inline">{hint}</em>}
      </span>
      {children}
      {hint && !inline && <span className="set-hint">{hint}</span>}
    </label>
  )
}

/** 密钥输入：有值时只显示掩码，点「修改」才换成一个空输入框，取消就还原 */
function SecretInput({ value, onChange, placeholder }: {
  value: string; onChange: (v: string) => void; placeholder?: string
}) {
  const [editing, setEditing] = useState(false)
  const backup = useRef(value)

  if (!editing) {
    return (
      <span className="set-secret">
        <input readOnly value={value} placeholder={placeholder}
          className={value ? 'set-masked' : ''}
          onFocus={(e) => e.currentTarget.blur()} />
        <button type="button" className="set-eye"
          onClick={() => { backup.current = value; onChange(''); setEditing(true) }}>
          {value ? '修改' : '填写'}
        </button>
      </span>
    )
  }
  return (
    <span className="set-secret">
      <input type="password" autoFocus value={value} placeholder={placeholder}
        spellCheck={false} autoComplete="new-password"
        onChange={(e) => onChange(e.target.value)} />
      <button type="button" className="set-eye" onClick={() => { onChange(backup.current); setEditing(false) }}>
        取消
      </button>
    </span>
  )
}

function PasswordForm() {
  const [oldPwd, setOld] = useState('')
  const [newPwd, setNew] = useState('')
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setMsg(null); setErr(null)
    try {
      await request('/api/auth/password', {
        method: 'POST', body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }),
      })
      setMsg('密码已修改，下次登录用新密码')
      setOld(''); setNew('')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    }
  }
  return (
    <section className="panel">
      <div className="panel-head">
        <div>
          <h2>登录密码</h2>
          <p>改完立刻生效，下一次登录用新密码</p>
        </div>
      </div>
      {msg && <div className="toast">{msg}</div>}
      {err && <div className="error">{err}</div>}
      <form className="set-body" onSubmit={submit}>
        <div className="set-grid">
          <Field label="原密码">
            <input type="password" value={oldPwd} onChange={(e) => setOld(e.target.value)}
              placeholder="当前正在用的密码" required autoComplete="current-password" />
          </Field>
          <Field label="新密码" hint="至少 6 位" inline>
            <input type="password" value={newPwd} onChange={(e) => setNew(e.target.value)}
              placeholder="新的登录密码" required minLength={6} autoComplete="new-password" />
          </Field>
        </div>
        <div className="set-foot">
          <span className="set-note">改完不用重启任何服务</span>
          <button className="jqbtn primary">保存新密码</button>
        </div>
      </form>
    </section>
  )
}

export default function Settings({ onOpenBot }: { onOpenBot?: () => void }) {
  const [cfg, setCfg] = useState<Config | null>(null)
  const [draft, setDraft] = useState<Config>({})
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [keyChanged, setKeyChanged] = useState(false)
  const [bot, setBot] = useState<{ running?: boolean; mode?: string } | null>(null)

  useEffect(() => {
    request<Config>('/api/config').then((c) => { setCfg(c); setDraft(c) }).catch(() => undefined)
  }, [])

  useEffect(() => {
    request<any>('/api/bot').then((b) => setBot({ running: b.running, mode: b.info?.mode }))
      .catch(() => undefined)
  }, [])

  async function save() {
    setSaving(true); setMsg(null); setErr(null); setKeyChanged(false)
    const payload: Config = { ...draft }
    for (const key of ['okx_api_key', 'okx_api_secret', 'okx_api_passphrase']) {
      if (!String(payload[key] ?? '').trim()) delete payload[key]   // 空着就不提交，别把已有密钥清掉
    }
    try {
      const updated = await request<Config>('/api/config', { method: 'PUT', body: JSON.stringify(payload) })
      const touchedKeys = ['okx_api_key', 'okx_api_secret', 'okx_api_passphrase'].some((k) => k in payload)
      setCfg(updated); setDraft(updated)
      setKeyChanged(touchedKeys && Boolean(bot?.running))
      request<any>('/api/bot').then((b) => setBot({ running: b.running, mode: b.info?.mode })).catch(() => undefined)
      setMsg(touchedKeys ? '密钥已保存，重启机器人后生效' : '配置已保存并即时生效')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally { setSaving(false) }
  }

  if (!cfg) return <div className="empty">加载中…</div>

  const fromOldConfig = String((cfg as any).keys_source ?? '') === 'freqtrade'
  const keyHint = '只显示后四位，点修改才换'
  const keysTag = fromOldConfig ? '密钥：freqtrade 老配置'
    : (draft.okx_api_key ? '密钥：已与后端同步' : '密钥：未配置')
  const text = (key: string) => String(draft[key] ?? '')
  const set = (key: string, value: string | number | boolean) => setDraft({ ...draft, [key]: value })

  return (
    <>
      {msg && <div className="toast">{msg}</div>}
      {err && <div className="error">{err}</div>}
      <PasswordForm />

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>交易所连接</h2>
            <p>只配 OKX 这边的连接，每笔保证金、持仓数、策略参数在「交易机器人」和策略源码里改</p>
          </div>
          <span className={`set-tag ${fromOldConfig ? 'warn' : ''}`}>{keysTag}</span>
        </div>

        <div className="set-body">
          <div className="set-grid">
            <Field label="运行模式" hint="true 是 OKX 模拟盘，false 是真实盘">
              <select value={String(draft.okx_demo)} onChange={(e) => set('okx_demo', e.target.value === 'true')}>
                <option value="true">模拟盘（true）</option>
                <option value="false">真实盘（false）</option>
              </select>
            </Field>
            <Field label="代理地址" hint="留空直连；本机 xray 是 http://127.0.0.1:10808">
              <input value={text('okx_proxy')} placeholder="http://127.0.0.1:10808"
                spellCheck={false} onChange={(e) => set('okx_proxy', e.target.value)} />
            </Field>
            <Field label="API Key" hint={keyHint}>
              <SecretInput value={text('okx_api_key')} placeholder="填了才会用于下单"
                onChange={(v) => set('okx_api_key', v)} />
            </Field>
            <Field label="API Secret" hint={keyHint}>
              <SecretInput value={text('okx_api_secret')} placeholder="留空表示不修改"
                onChange={(v) => set('okx_api_secret', v)} />
            </Field>
            <Field label="API Passphrase" hint={keyHint}>
              <SecretInput value={text('okx_api_passphrase')} placeholder="留空表示不修改"
                onChange={(v) => set('okx_api_passphrase', v)} />
            </Field>
            <div className="set-tips">
              <b>密钥怎么用</b>
              <span>保存后只回显后四位。机器人重启时才重新读密钥，改完在「交易机器人」页点停止再启动即可。</span>
            </div>
          </div>
        </div>

        <div className="set-foot set-foot-flush">
          <span className="set-note">
            {bot?.running
              ? `机器人正在跑（${bot.mode === 'dry_run' ? 'dry run' : 'OKX 模拟盘'}），改密钥要重启才生效`
              : '机器人当前没在跑，保存后下次启动就用新配置'}
          </span>
          {keyChanged && onOpenBot && (
            <button className="jqbtn" onClick={onOpenBot}>去交易机器人页重启</button>
          )}
          <button className="jqbtn primary" onClick={save} disabled={saving}>
            {saving ? '保存中…' : '保存并生效'}
          </button>
        </div>
      </section>
    </>
  )
}
