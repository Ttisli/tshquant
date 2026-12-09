import { useEffect, useRef, useState } from 'react'
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from 'lightweight-charts'
import { boll, ema as emaCalc, kdj, macd as macdCalc, rsi as rsiCalc, sma } from './indicators'

export type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

/** "12-09 20:45" / "2026-12-09 20:45" → UTC 秒 */
function toTs(t: string): number {
  const iso = t.length <= 11 ? `${new Date().getFullYear()}-${t}` : t
  const ms = Date.parse(iso.replace(' ', 'T'))
  return Math.floor((Number.isFinite(ms) ? ms : Date.now()) / 1000)
}

type IndKey = 'ma' | 'ema' | 'boll' | 'macd' | 'rsi' | 'kdj' | 'atr'

const PANE: Record<IndKey, number> = { ma: 0, ema: 0, boll: 0, macd: 1, rsi: 2, kdj: 3, atr: 4 }

export default function TVChart({ bars, height = 460, resetKey = '' }: { bars: Bar[]; height?: number; resetKey?: string }) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const seriesRef = useRef<Record<string, any>>({})
  const [hover, setHover] = useState<Bar | null>(null)
  const [on, setOn] = useState<Record<IndKey, boolean>>({
    ma: true, ema: false, boll: false, macd: false, rsi: false, kdj: false, atr: false,
  })
  const toggle = (k: IndKey) => setOn((s) => ({ ...s, [k]: !s[k] }))
  const key = Object.entries(on).filter(([, v]) => v).map(([k]) => k).join(',')
  const lastReset = useRef('')

  // 结构变化（开关指标）时重建图表：lightweight-charts 的 pane 不好中途增删
  useEffect(() => {
    if (!box.current) return
    const chart = createChart(box.current, {
      layout: {
        background: { type: ColorType.Solid, color: '#ffffff' },
        textColor: '#475467',
        fontFamily: 'ui-monospace, Menlo, monospace',
        fontSize: 11,
        panes: { separatorColor: '#eef1f5', separatorHoverColor: '#d0d5dd', enableResize: true },
      },
      grid: { vertLines: { color: '#f4f6f8' }, horzLines: { color: '#f4f6f8' } },
      rightPriceScale: { borderColor: '#e4e7ec', scaleMargins: { top: 0.08, bottom: 0.24 } },
      timeScale: { borderColor: '#e4e7ec', timeVisible: true, secondsVisible: false, rightOffset: 4 },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#98a2b3', width: 1, style: 3, labelBackgroundColor: '#475467' },
        horzLine: { color: '#98a2b3', width: 1, style: 3, labelBackgroundColor: '#475467' },
      },
      localization: { locale: 'zh-CN' },
      height,
    })
    chartRef.current = chart
    seriesRef.current = {}

    seriesRef.current.candle = chart.addSeries(CandlestickSeries, {
      upColor: '#12b76a', downColor: '#f04438', wickUpColor: '#12b76a', wickDownColor: '#f04438',
      borderVisible: false, priceLineVisible: true, lastValueVisible: true,
    })
    seriesRef.current.vol = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' }, priceScaleId: 'vol', lastValueVisible: false, priceLineVisible: false,
    })
    chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } })

    const line = (key2: string, pane: number, color: string, width: 1 | 2 = 1) => {
      seriesRef.current[key2] = chart.addSeries(LineSeries, {
        color, lineWidth: width, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      }, pane)
    }
    const hist = (key2: string, pane: number) => {
      seriesRef.current[key2] = chart.addSeries(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, pane)
    }

    if (on.ma) { line('ma20', 0, '#e08a3c'); line('ma60', 0, '#7a5af8'); line('ma200', 0, '#1a6fe0') }
    if (on.ema) { line('ema12', 0, '#12b76a'); line('ema144', 0, '#f04438') }
    if (on.boll) { line('bollUp', 0, '#7a5af8'); line('bollMid', 0, '#98a2b3'); line('bollLow', 0, '#7a5af8') }
    if (on.macd) { hist('macdHist', 1); line('dif', 1, '#1a6fe0'); line('dea', 1, '#e08a3c') }
    if (on.rsi) { line('rsi', 2, '#7a5af8', 2) }
    if (on.kdj) { line('k', 3, '#1a6fe0'); line('d', 3, '#e08a3c'); line('j', 3, '#7a5af8') }
    if (on.atr) { line('atr', 4, '#475467') }

    const ref = (k: string) => seriesRef.current[k] as any
    const tag = (k: string, prices: number[], color: string) => {
      const series = ref(k)
      if (!series) return
      prices.forEach((price) => series.createPriceLine({
        price, color, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '',
      }))
    }
    tag('rsi', [70, 30], 'rgba(240,68,56,0.35)')
    tag('dif', [0], 'rgba(71,84,103,0.45)')

    chart.subscribeCrosshairMove((param) => {
      if (!param.time) { setHover(null); return }
      const data = param.seriesData.get(seriesRef.current.candle as never) as
        { open?: number; high?: number; low?: number; close?: number } | undefined
      if (!data || data.close === undefined) { setHover(null); return }
      setHover(bars.find((b) => toTs(b.t) === Math.round(Number(param.time))) ?? null)
    })

    const ro = new ResizeObserver(() => {
      if (box.current) chart.applyOptions({ width: box.current.clientWidth })
    })
    ro.observe(box.current)
    chart.applyOptions({ width: box.current.clientWidth })
    return () => { ro.disconnect(); chart.remove(); chartRef.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height, key])

  useEffect(() => {
    const s = seriesRef.current
    if (!s.candle || !bars.length) return
    const times = bars.map((b) => toTs(b.t) as UTCTimestamp)
    const closes = bars.map((b) => b.c)
    s.candle.setData(
      bars.map((b, i) => ({ time: times[i], open: b.o, high: b.h, low: b.l, close: b.c })))
    s.vol.setData(bars.map((b, i) => ({
      time: times[i], value: b.v, color: b.c >= b.o ? 'rgba(18,183,106,0.35)' : 'rgba(240,68,56,0.35)',
    })))
    const put = (key2: string, values: (number | undefined)[], colors?: (string | undefined)[]) => {
      const series = s[key2]
      if (!series) return
      const pts = bars.map((_, i) => (values[i] === undefined ? null : {
        time: times[i], value: values[i] as number,
        ...(colors ? { color: colors[i] } : {}),
      })).filter(Boolean)
      series.setData(pts as never)
    }
    if (on.ma) {
      put('ma20', sma(closes, 20)); put('ma60', sma(closes, 60)); put('ma200', sma(closes, 200))
    }
    if (on.ema) { put('ema12', emaCalc(closes, 12)); put('ema144', emaCalc(closes, 144)) }
    if (on.boll) {
      const b = boll(closes, 20, 2)
      put('bollUp', b.upper); put('bollMid', b.mid); put('bollLow', b.lower)
    }
    if (on.macd) {
      const m = macdCalc(closes)
      put('dif', m.dif); put('dea', m.dea)
      put('macdHist', m.hist, m.hist.map((v) => (v === undefined ? undefined : v >= 0 ? '#12b76a' : '#f04438')))
    }
    if (on.rsi) put('rsi', rsiCalc(closes, 14))
    if (on.kdj) {
      const k = kdj(bars.map((b) => b.h), bars.map((b) => b.l), closes)
      put('k', k.k); put('d', k.d); put('j', k.j)
    }
    // 只有换了交易对、周期、数据源才回到默认视野；定时刷新不动缩放
    if (lastReset.current !== resetKey) {
      lastReset.current = resetKey
      chartRef.current?.timeScale().fitContent()
    }
  }, [bars, key, resetKey])

  const view = hover ?? bars[bars.length - 1]
  const chg = view ? ((view.c - view.o) / view.o) * 100 : 0

  const CHIPS: Array<[IndKey, string]> = [
    ['ma', 'MA'], ['ema', 'EMA'], ['boll', 'BOLL'], ['macd', 'MACD'], ['rsi', 'RSI'], ['kdj', 'KDJ'], ['atr', 'ATR'],
  ]

  return (
    <div className="tv-wrap">
      <div className="tv-legend">
        {view ? (
          <>
            <span>开 <b>{view.o}</b></span>
            <span>高 <b>{view.h}</b></span>
            <span>低 <b>{view.l}</b></span>
            <span>收 <b className={chg >= 0 ? 'num-pos' : 'num-neg'}>{view.c}</b></span>
            <span className={chg >= 0 ? 'num-pos' : 'num-neg'}>{chg.toFixed(2)}%</span>
            <span>量 <b>{Math.round(view.v).toLocaleString()}</b></span>
            <span className="muted">{view.t}</span>
          </>
        ) : <span className="muted">没有数据</span>}
        <div className="tv-chips">
          {CHIPS.map(([k, label]) => (
            <button key={k} className={`tv-chip ${on[k] ? 'on' : ''}`} onClick={() => toggle(k)}>{label}</button>
          ))}
        </div>
      </div>
      <div ref={box} className="tv-canvas" />
    </div>
  )
}
