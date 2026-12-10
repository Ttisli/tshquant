import { useEffect, useState } from 'react'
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

/** 密钥输入：默认遮起来，点右侧眼睛看明文 */
function SecretInput({ value, onChange, placeholder }: {
  value: string; onChange: (v: string) => void; placeholder?: string
}) {
  const [show, setShow] = useState(false)
  return (
    <span className="set-secret">
      <input
        type={show ? 'text' : 'password'}
        value={value}
        placeholder={placeholder}
        spellCheck={false}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
      <button type="button" className="set-eye" onClick={() => setShow(!show)} title={show ? '遮盖' : '显示'}>
        {show ? '隐藏' : '显示'}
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

export default function Settings() {
  const [cfg, setCfg] = useState<Config | null>(null)
  const [draft, setDraft] = useState<Config>({})
  const [msg, setMsg] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    request<Config>('/api/config').then((c) => { setCfg(c); setDraft(c) }).catch(() => undefined)
  }, [])

  async function save() {
    setSaving(true); setMsg(null); setErr(null)
    try {
      const updated = await request<Config>('/api/config', { method: 'PUT', body: JSON.stringify(draft) })
      setCfg(updated); setDraft(updated)
      setMsg('配置已保存并即时生效')
    } catch (e) {
      setErr(String(e instanceof Error ? e.message : e))
    } finally { setSaving(false) }
  }

  if (!cfg) return <div className="empty">加载中…</div>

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
          <span className="set-tag">桥接 / 交易所</span>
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
            <Field label="API Key" hint="只存后四位回显">
              <SecretInput value={text('okx_api_key')} placeholder="填了才会用于下单"
                onChange={(v) => set('okx_api_key', v)} />
            </Field>
            <Field label="API Secret" hint="留空或 ****** 表示不改">
              <SecretInput value={text('okx_api_secret')} placeholder="留空表示不修改"
                onChange={(v) => set('okx_api_secret', v)} />
            </Field>
            <Field label="API Passphrase" hint="OKX 创建密钥时自己设的那串">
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
          <span className="set-note">改完保存即可，立刻生效</span>
          <button className="jqbtn primary" onClick={save} disabled={saving}>
            {saving ? '保存中…' : '保存并生效'}
          </button>
        </div>
      </section>
    </>
  )
}
