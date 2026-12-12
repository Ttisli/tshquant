export type Status = {
  running: boolean
  mode: string
  equity: number
  peak_equity: number
  open_positions: Array<Record<string, unknown>>
  last_cycle_ts: number
  last_error: string | null
  pairs: string[]
}

export type Trade = {
  pair: string
  side: string
  entry_price: number
  exit_price: number
  pnl: number
  reason: string
  exit_ts: number
}

export type LogLine = { seq: number; ts: string; level: string; logger: string; message: string }

export type Param = {
  key: string
  label: string
  type: string
  value: number | boolean | string
  min?: number
  max?: number
  step?: number
  options: string[]
}

export type Strategy = {
  id: string
  name: string
  summary: string
  timeframe: string
  side: string
  tags: string[]
  params: Param[]
}

export type BacktestResp = {
  summary: {
    trades: number
    final_equity: number
    net_pct: number
    max_drawdown_pct: number
    win_rate: number
    profit_factor: number
  }
  equity: { date: string; equity: number }[]
  trades: Record<string, unknown>[]
}

const TOKEN_KEY = 'qlab_token'

export const auth = {
  get token() {
    return localStorage.getItem(TOKEN_KEY) || ''
  },
  set token(v: string) {
    if (v) localStorage.setItem(TOKEN_KEY, v)
    else localStorage.removeItem(TOKEN_KEY)
  },
  clear() {
    localStorage.removeItem(TOKEN_KEY)
  },
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json', ...(init.headers as any) }
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`
  const res = await fetch(path, { ...init, headers })
  if (res.status === 401) {
    auth.clear()
    throw new Error('登录已失效，请重新登录')
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    throw new Error(body.detail || `请求失败 ${res.status}`)
  }
  return res.json() as Promise<T>
}

export type FtStrategy = { file: string; class: string; timeframe: string; bytes: number }

export type PairInfo = { pair: string; file: string; market: string; size_mb: number }

export const api = {
  pairs: () => request<{ items: PairInfo[]; swap: string[]; default: string[] }>('/api/pairs'),
  register: (account: string, password: string) =>
    request<{ token: string; user: { email: string } }>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ account, password }),
    }),
  login: (account: string, password: string) =>
    request<{ token: string; user: { email: string } }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ account, password }),
    }),
  me: () => request<{ email: string }>('/api/auth/me'),
  status: () => request<Status>('/api/status'),
  logs: () => request<LogLine[]>('/api/logs?limit=300'),
  strategies: () =>
    request<{ active: string | null; running: boolean; freqtrade: { private: FtStrategy[]; mine: FtStrategy[] } }>(
      '/api/strategies',
    ),
  createStrategy: (name: string, scope: 'mine' | 'private') =>
    request<{ ok: boolean; file: string; name: string; content: string }>('/api/strategies/new', {
      method: 'POST',
      body: JSON.stringify({ name, scope }),
    }),
  strategySource: (scope: string, name: string) =>
    request<{ content: string; bytes: number; editable: boolean }>(
      `/api/strategies/${scope}/${encodeURIComponent(name)}/source`,
    ),
  alertStatus: () => request<Record<string, any>>('/api/alert'),
  alertTest: () => request<Record<string, any>>('/api/alert/test', { method: 'POST' }),
  alertRefresh: () => request<Record<string, any>>('/api/alert/refresh', { method: 'POST' }),
  deleteStrategy: (scope: string, name: string) =>
    request<{ ok: boolean; deleted: string }>(`/api/strategies/${scope}/${encodeURIComponent(name)}`, {
      method: 'DELETE',
    }),
  saveStrategySource: (scope: string, name: string, content: string) =>
    request<{ ok: boolean; bytes: number }>(`/api/strategies/${scope}/${encodeURIComponent(name)}/source`, {
      method: 'PUT',
      body: JSON.stringify({ content }),
    }),
  changePassword: (old_password: string, new_password: string) =>
    request('/api/auth/password', { method: 'POST', body: JSON.stringify({ old_password, new_password }) }),
  createBacktestJob: (body: Record<string, unknown>) =>
    request<{ job_id: string; status: string }>('/api/backtest/jobs', { method: 'POST', body: JSON.stringify(body) }),
  backtestJob: (id: string) => request<Record<string, any>>(`/api/backtest/jobs/${id}`),
  backtestJobs: () => request<Record<string, any>[]>('/api/backtest/jobs'),
  backtestLog: (id: string, tail = 200) =>
    request<Record<string, any>>(`/api/backtest/jobs/${id}/log?tail=${tail}`),
  pauseJob: (id: string) => request<{ paused: boolean }>(`/api/backtest/jobs/${id}/pause`, { method: 'POST' }),
  resumeJob: (id: string) => request<{ paused: boolean }>(`/api/backtest/jobs/${id}/resume`, { method: 'POST' }),
  cancelJob: (id: string) => request<{ canceled: boolean }>(`/api/backtest/jobs/${id}/cancel`, { method: 'POST' }),
  backtestHistory: () => request<HistoryItem[]>('/api/backtest/history'),
  historyDelete: (ids: string[]) =>
    request<{ removed: number; left: number }>('/api/backtest/history/delete', {
      method: 'POST', body: JSON.stringify({ ids }),
    }),
  exportTrades: async (id: string) => {
    const res = await fetch(`/api/backtest/jobs/${id}/trades.xlsx`, {
      headers: auth.token ? { Authorization: `Bearer ${auth.token}` } : {},
    })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? '导出失败')
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `backtest_${id}_trades.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 4000)
  },
  historyItem: (id: string) => request<Record<string, any>>(`/api/backtest/history/${id}`),
  historyLog: (id: string) => request<{ log: string }>(`/api/backtest/history/${id}/log`),
  uploadStrategy: async (file: File) => {
    const form = new FormData()
    form.append('file', file)
    const res = await fetch('/api/strategies/upload', {
      method: 'POST',
      headers: auth.token ? { Authorization: `Bearer ${auth.token}` } : {},
      body: form,
    })
    if (!res.ok) throw new Error((await res.json()).detail ?? '上传失败')
    return res.json()
  },
}

export function wsUrl(): string {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${location.host}/ws?token=${encodeURIComponent(auth.token)}`
}

export type RuntimeConfig = Record<string, string | number | boolean>

export type BotTrade = {
  pair: string
  amount?: number
  open_rate?: number
  current_rate?: number
  profit_abs?: number
  profit_pct?: number
  open_date?: string
  stake?: number
  leverage?: number | null
  close_rate?: number
  close_date?: string
  exit_reason?: string
}

export type BotSnapshot = {
  running: boolean
  pid: number | null
  info: Record<string, any>
  whitelist: string[]
  gateway: boolean
  open_trades: BotTrade[]
  profit: Record<string, any>
  balance: { balance?: number; available?: number; symbol?: string } | Record<string, never>
  closed: BotTrade[]
  events: BotEvent[]
  log: string[]
}

export type BotEvent = {
  ts?: string
  type: 'open' | 'close' | 'start' | 'stop'
  pair?: string
  price?: number
  amount?: number
  stake?: number
  leverage?: number | null
  profit_abs?: number | null
  profit_pct?: number | null
  reason?: string | null
  side?: 'long' | 'short' | string
  strategy?: string
  pairs?: number
  mode?: string
}

export type BotStrategy = { class: string; file: string; timeframe: string; bytes: number; scope: string }

export type WsPairState = {
  last_ts: number
  bars: number
  lag_ms_median: number | null
  lag_ms_p90: number | null
  lag_ms_max: number | null
  lags: number[]
  backfilled: number
}

export type WsBar = { ts: number; n: number; median_ms: number; max_ms: number }

export type WsState = {
  connected?: boolean
  uptime_s?: number
  reconnects?: number
  messages?: number
  last_msg_age_s?: number | null
  pairs?: Record<string, WsPairState>
  history?: WsBar[]
  bar_ms?: number
  server_ms?: number
  updated?: string | null
  note?: string
}

export const botApi = {
  screenPairs: (body: Record<string, unknown>) =>
    request<ScreenResult>('/api/pairs/screen', { method: 'POST', body: JSON.stringify(body) }),
  status: () => request<BotSnapshot>('/api/bot'),
  wsState: () => request<WsState>('/api/bot/ws'),
  strategies: () =>
    request<{ items: BotStrategy[]; current: string | null; running: boolean }>('/api/bot/strategies'),
  start: (body: {
    strategy: string
    scope: string
    pairs: string[]
    stake: number
    max_open: number
    dry_run: boolean
    stoploss?: number
    trailing?: boolean
    trailing_start?: number
    trailing_gap?: number
    tp0?: number
    tp30?: number
    tp60?: number
    stake_mode?: string
    stake_pct?: number
  }) => request<Record<string, any>>('/api/bot/start', { method: 'POST', body: JSON.stringify(body) }),
  stop: () => request<Record<string, any>>('/api/bot/stop', { method: 'POST' }),
  logPage: (page: number, size = 200) =>
    request<{ lines: string[]; total: number; page: number; size: number; pages: number }>(
      `/api/bot/log?page=${page}&size=${size}`),
  eventsPage: (page: number, size = 10) =>
    request<{ items: BotEvent[]; total: number; page: number; size: number; pages: number }>(
      `/api/bot/events?page=${page}&size=${size}`),
}


export const configApi = {
  get: () => request<RuntimeConfig>('/api/config'),
  save: (values: RuntimeConfig) => request<RuntimeConfig>('/api/config', { method: 'PUT', body: JSON.stringify(values) }),
}

export type Dataset = { name: string; path: string; dir: string; rows: number; start: string; end: string; size_mb: number }

export type DownloadResult = {
  pair: string
  bar?: string
  file?: string
  added?: number
  rows?: number
  start?: string
  end?: string
  requested?: string[]
  gaps?: string[][]
  rebuilt?: string[]
  skipped?: boolean
  note?: string
  error?: string
}

export type DownloadJob = {
  id: string
  status: 'queued' | 'running' | 'done' | 'error'
  total_pairs: number
  done_pairs: number
  current: string | null
  current_rows: number
  expected_per_pair: number
  added: number
  progress: string
  error?: string
  request?: { pairs: string[]; start: string; end: string; bar: string }
  results: DownloadResult[]
}

export const dataApi = {
  list: () => request<Dataset[]>('/api/datasets'),
  download: (body: { pairs: string[]; start: string; end: string; bar: string }) =>
    request<{ job_id: string; status: string; total_pairs: number }>('/api/datasets/download', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  job: (id: string) => request<DownloadJob>(`/api/datasets/jobs/${id}`),
  jobs: () => request<DownloadJob[]>('/api/datasets/jobs'),
}

export type HistoryItem = {
  id: string
  status: string
  strategy?: string
  scope?: string
  pairs?: string[]
  start?: string
  end?: string
  wallet?: number
  stake?: number
  max_open?: number
  finished: number
  summary?: { trades: number; net_pct: number; max_drawdown_pct: number; win_rate: number; profit_factor: number }
  error?: string
}

export type ScreenItem = {
  pair: string
  turnover_usd: number
  spread_bps: number
  depth_usd: number
  local_days: number | null
  ok: boolean
  reasons: string[]
}

export type ScreenResult = {
  pairs: string[]
  items: ScreenItem[]
  rejected: ScreenItem[]
  total_candidates: number
}

export type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }
export const marketApi = {
  candles: (pair: string, limit: number) =>
    request<{ pair: string; bars: Bar[] }>(`/api/candles?pair=${encodeURIComponent(pair)}&limit=${limit}`),
}
