import { useEffect, useRef, useState } from 'react'
import { api, request } from '../api'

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
  const [alertInfo, setAlertInfo] = useState<Record<string, any> | null>(null)
  const [alertMsg, setAlertMsg] = useState<string | null>(null)
  const [keyChanged, setKeyChanged] = useState(false)
  const [bot, setBot] = useState<{ running?: boolean; mode?: string } | null>(null)

  useEffect(() => {
    request<Config>('/api/config').then((c) => { setCfg(c); setDraft(c) }).catch(() => undefined)
    api.alertStatus().then(setAlertInfo).catch(() => undefined)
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

      <section className="panel">
        <div className="panel-head">
          <div>
            <h2>钉钉实时面板</h2>
            <p>改完保存即时生效，告警服务每轮重新读这份配置，不用重启</p>
          </div>
          <span className={`set-tag ${alertInfo?.service === 'active' ? '' : 'warn'}`}>
            服务 {alertInfo?.service === 'active' ? '运行中' : (alertInfo?.service ?? '未知')}
          </span>
        </div>
        {alertMsg && <div className="toast">{alertMsg}</div>}
        <div className="set-body">
          <div className="set-grid">
            <Field label="面板开关" hint="关掉后卡片和告警都停">
              <select value={String(draft.alert_enabled)} onChange={(e) => set('alert_enabled', e.target.value === 'true')}>
                <option value="true">开启</option>
                <option value="false">关闭</option>
              </select>
            </Field>
            <Field label="刷新间隔（分钟）" hint="最小 1，默认 5">
              <input type="number" min={1} max={120} value={Number(draft.alert_digest_min ?? 5)}
                onChange={(e) => set('alert_digest_min', Number(e.target.value))} />
            </Field>
            <Field label="零信号提醒（小时）" hint="超过这么久没触发提醒一次，0 关闭">
              <input type="number" min={0} max={720} value={Number(draft.alert_zero_hours ?? 24)}
                onChange={(e) => set('alert_zero_hours', Number(e.target.value))} />
            </Field>
            <Field label="额外文字摘要" hint="开着每轮多发一条文字">
              <select value={String(draft.alert_text_digest)} onChange={(e) => set('alert_text_digest', e.target.value === 'true')}>
                <option value="false">只刷面板</option>
                <option value="true">面板 + 文字</option>
              </select>
            </Field>
            <Field label="面板所在群" hint="群 openConversationId，换群后点重建面板">
              <input value={String(draft.alert_card_group ?? '')} spellCheck={false}
                onChange={(e) => set('alert_card_group', e.target.value)} />
            </Field>
            <Field label="告警机器人" hint="robotCode，发文字用">
              <input value={String(draft.alert_robot_code ?? '')} spellCheck={false}
                onChange={(e) => set('alert_robot_code', e.target.value)} />
            </Field>
            <Field label="接收人姓名">
              <input value={String(draft.alert_to ?? '')} onChange={(e) => set('alert_to', e.target.value)} />
            </Field>
            <Field label="接收人 userId">
              <input value={String(draft.alert_user_id ?? '')} spellCheck={false}
                onChange={(e) => set('alert_user_id', e.target.value)} />
            </Field>
            <div className="set-tips">
              <b>通道自检</b>
              <span>
                卡片{alertInfo?.card_biz_id ? '已创建' : '未创建'}，
                {alertInfo?.last_signal ? '有触发记录' : '还没触发过'}。
                先保存，再点发送测试。
              </span>
            </div>
          </div>
        </div>
        <div className="set-foot set-foot-flush">
          <span className="set-note">保存后按新配置推送</span>
          <button className="jqbtn" onClick={async () => {
            try {
              const r: any = await api.alertTest()
              setAlertMsg(r.ok ? `测试消息已发出（${r.to}）` : '发送失败，检查群和机器人配置')
            } catch (e) { setAlertMsg(String(e instanceof Error ? e.message : e)) }
          }}>发送测试</button>
          <button className="jqbtn" onClick={async () => {
            try {
              await api.alertRefresh()
              setAlertMsg('已请求重建面板，下一个周期会发一张新的')
            } catch (e) { setAlertMsg(String(e instanceof Error ? e.message : e)) }
          }}>重建面板</button>
          <button className="jqbtn primary" onClick={save} disabled={saving}>
            {saving ? '保存中…' : '保存告警配置'}
          </button>
        </div>
      </section>
    </>
  )
}
