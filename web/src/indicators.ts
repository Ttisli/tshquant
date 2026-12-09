/** 常用技术指标，纯函数，输入收盘/高低价序列，返回与输入等长的数组（不足处为 undefined）。 */

export type Num = (number | undefined)[]

export function sma(values: number[], period: number): Num {
  const out: Num = []
  let sum = 0
  values.forEach((v, i) => {
    sum += v
    if (i >= period) sum -= values[i - period]
    out.push(i >= period - 1 ? sum / period : undefined)
  })
  return out
}

export function ema(values: number[], period: number): Num {
  const k = 2 / (period + 1)
  const out: Num = []
  let prev: number | undefined
  values.forEach((v, i) => {
    if (i < period - 1) { out.push(undefined); return }
    prev = prev === undefined
      ? values.slice(0, period).reduce((a, b) => a + b, 0) / period
      : v * k + prev * (1 - k)
    out.push(prev)
  })
  return out
}

export function boll(closes: number[], period = 20, mult = 2) {
  const mid = sma(closes, period)
  const upper: Num = []
  const lower: Num = []
  closes.forEach((_, i) => {
    if (i < period - 1) { upper.push(undefined); lower.push(undefined); return }
    const win = closes.slice(i - period + 1, i + 1)
    const m = mid[i] as number
    const sd = Math.sqrt(win.reduce((a, b) => a + (b - m) ** 2, 0) / period)
    upper.push(m + mult * sd)
    lower.push(m - mult * sd)
  })
  return { mid, upper, lower }
}

export function rsi(closes: number[], period = 14): Num {
  const out: Num = []
  let avgGain = 0
  let avgLoss = 0
  closes.forEach((c, i) => {
    if (i === 0) { out.push(undefined); return }
    const ch = c - closes[i - 1]
    const gain = Math.max(ch, 0)
    const loss = Math.max(-ch, 0)
    if (i <= period) {
      avgGain = (avgGain * (i - 1) + gain) / i
      avgLoss = (avgLoss * (i - 1) + loss) / i
      out.push(i === period ? (avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss)) : undefined)
      return
    }
    avgGain = (avgGain * (period - 1) + gain) / period
    avgLoss = (avgLoss * (period - 1) + loss) / period
    out.push(avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss))
  })
  return out
}

export function macd(closes: number[], fast = 12, slow = 26, signal = 9) {
  const e12 = ema(closes, fast)
  const e26 = ema(closes, slow)
  const dif: Num = closes.map((_, i) =>
    e12[i] !== undefined && e26[i] !== undefined ? (e12[i] as number) - (e26[i] as number) : undefined)
  const difVals = dif.map((v) => (v === undefined ? 0 : v))
  const dea = ema(difVals, signal).map((v, i) => (dif[i] === undefined ? undefined : v))
  const hist: Num = dif.map((v, i) =>
    v !== undefined && dea[i] !== undefined ? ((v as number) - (dea[i] as number)) * 2 : undefined)
  return { dif, dea, hist }
}

export function kdj(highs: number[], lows: number[], closes: number[], n = 9, k3 = 3, d3 = 3) {
  const rsv: Num = []
  closes.forEach((c, i) => {
    if (i < n - 1) { rsv.push(undefined); return }
    const hh = Math.max(...highs.slice(i - n + 1, i + 1))
    const ll = Math.min(...lows.slice(i - n + 1, i + 1))
    rsv.push(hh === ll ? 50 : ((c - ll) / (hh - ll)) * 100)
  })
  const k: Num = []
  const d: Num = []
  const j: Num = []
  let pk = 50
  let pd = 50
  rsv.forEach((v) => {
    if (v === undefined) { k.push(undefined); d.push(undefined); j.push(undefined); return }
    pk = ((k3 - 1) * pk + v) / k3
    pd = ((d3 - 1) * pd + pk) / d3
    k.push(pk); d.push(pd); j.push(3 * pk - 2 * pd)
  })
  return { k, d, j }
}

export function atr(highs: number[], lows: number[], closes: number[], period = 14): Num {
  const tr: number[] = []
  closes.forEach((c, i) => {
    if (i === 0) { tr.push(highs[0] - lows[0]); return }
    tr.push(Math.max(highs[i] - lows[i], Math.abs(highs[i] - closes[i - 1]), Math.abs(lows[i] - closes[i - 1])))
  })
  return ema(tr, period)
}
