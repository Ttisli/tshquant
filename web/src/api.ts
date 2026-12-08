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
}

const base = ''

export async function getStatus(): Promise<Status> {
  return (await fetch(`${base}/api/status`)).json()
}

export async function getTrades(): Promise<Trade[]> {
  return (await fetch(`${base}/api/trades?limit=50`)).json()
}

export async function startEngine(): Promise<void> {
  await fetch(`${base}/api/engine/start`, { method: 'POST' })
}

export async function stopEngine(): Promise<void> {
  await fetch(`${base}/api/engine/stop`, { method: 'POST' })
}

export async function runBacktest(body: {
  pair: string
  start?: string
  end?: string
  margin_per_trade?: number
  leverage?: number
}): Promise<BacktestResp> {
  const res = await fetch(`${base}/api/backtest`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw new Error((await res.json()).detail ?? 'backtest failed')
  return res.json()
}
