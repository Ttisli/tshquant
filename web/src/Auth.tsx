import { useState } from 'react'
import { api, auth } from './api'

export default function Auth({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [account, setAccount] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const res = mode === 'login' ? await api.login(account, password) : await api.register(account, password)
      auth.token = res.token
      onDone()
    } catch (err) {
      setError(String(err instanceof Error ? err.message : err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-wrap">
      <form className="auth-card" onSubmit={submit}>
        <h1>QuantLab</h1>
        <p className="muted">
          {mode === 'login' ? '默认账号 admin / 123456789，登录后可自行注册新账号' : '创建一个新账号，数据只存在这台服务器'}
        </p>
        <label>
          账号 / 邮箱
          <input value={account} onChange={(e) => setAccount(e.target.value)} required minLength={3} placeholder="admin 或 你的邮箱" />
        </label>
        <label>
          密码
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={6} />
        </label>
        {error && <div className="error">{error}</div>}
        <button disabled={busy}>{busy ? '处理中…' : mode === 'login' ? '登录' : '注册并登录'}</button>
        <button type="button" className="link" onClick={() => setMode(mode === 'login' ? 'register' : 'login')}>
          {mode === 'login' ? '没有账号？去注册' : '已有账号？去登录'}
        </button>
      </form>
    </div>
  )
}
