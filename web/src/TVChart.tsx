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

export type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

/** 把 "12-09 20:45" 这类本地时间串转成 lightweight-charts 要的 UTC 秒 */
function toTs(t: string): number {
  const iso = t.length <= 11 ? `${new Date().getFullYear()}-${t}` : t
  const ms = Date.parse(iso.replace(' ', 'T'))
  return Math.floor((Number.isFinite(ms) ? ms : Date.now()) / 1000) as unknown as number
}

function ema(values: number[], period: number): (number | undefined)[] {
  const k = 2 / (period + 1)
  const out: (number | undefined)[] = []
  let prev: number | undefined
  values.forEach((v, i) => {
    if (i < period - 1) { out.push(undefined); return }
    prev = prev === undefined ? values.slice(0, period).reduce((a, b) => a + b, 0) / period : v * k + prev * (1 - k)
    out.push(prev)
  })
  return out
}

type Props = { bars: Bar[]; height?: number }

export default function TVChart({ bars, height = 460 }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const maRefs = useRef<Record<string, ISeriesApi<'Line'> | null>>({})
  const [hover, setHover] = useState<Bar | null>(null)
  const [showMa, setShowMa] = useState(true)

  useEffect(() => {
    if (!box.current) return
    const chart = createChart(box.current, {
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#ffffff' },
        textColor: '#475467',
        fontFamily: 'ui-monospace, Menlo, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#f4f6f8' },
        horzLines: { color: '#f4f6f8' },
      },
      rightPriceScale: { borderColor: '#e4e7ec', scaleMargins: { top: 0.08, bottom: 0.26 } },
      timeScale: { borderColor: '#e4e7ec', timeVisible: true, secondsVisible: false, rightOffset: 4 },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: '#98a2b3', width: 1, style: 3, labelBackgroundColor: '#475467' },
        horzLine: { color: '#98a2b3', width: 1, style: 3, labelBackgroundColor: '#475467' },
      },
      localization: { locale: 'zh-CN' },
    })
    chartRef.current = chart

    candleRef.current = chart.addSeries(CandlestickSeries, {
      upColor: '#12b76a', downColor: '#f04438',
      wickUpColor: '#12b76a', wickDownColor: '#f04438',
      borderVisible: false,
      priceLineVisible: true,
      lastValueVisible: true,
    })
    volRef.current = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'vol',
      lastValueVisible: false,
      priceLineVisible: false,
    })
    chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.78, bottom: 0 } })

    const specs: Array<[string, string]> = [['ma20', '#e08a3c'], ['ma60', '#7a5af8'], ['ma200', '#1a6fe0']]
    specs.forEach(([key, color]) => {
      maRefs.current[key] = chart.addSeries(LineSeries, {
        color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
      })
    })

    chart.subscribeCrosshairMove((param) => {
      if (!param.time) { setHover(null); return }
      const data = param.seriesData.get(candleRef.current as never) as
        { open?: number; high?: number; low?: number; close?: number } | undefined
      if (!data || data.close === undefined) { setHover(null); return }
      const idx = Math.round(Number(param.time))
      const src = bars.find((b) => toTs(b.t) === idx)
      setHover(src ?? null)
    })

    const ro = new ResizeObserver(() => {
      if (box.current) chart.applyOptions({ width: box.current.clientWidth })
    })
    ro.observe(box.current)
    chart.applyOptions({ width: box.current.clientWidth })

    return () => { ro.disconnect(); chart.remove(); chartRef.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height])

  useEffect(() => {
    if (!candleRef.current || !volRef.current) return
    const candles = bars.map((b) => ({ time: toTs(b.t) as UTCTimestamp, open: b.o, high: b.h, low: b.l, close: b.c }))
    candleRef.current.setData(candles)
    volRef.current.setData(bars.map((b) => ({
      time: toTs(b.t) as UTCTimestamp,
      value: b.v,
      color: b.c >= b.o ? 'rgba(18,183,106,0.35)' : 'rgba(240,68,56,0.35)',
    })))
    const closes = bars.map((b) => b.c)
    const specs: Array<[string, number]> = [['ma20', 20], ['ma60', 60], ['ma200', 200]]
    specs.forEach(([key, period]) => {
      const series = maRefs.current[key]
      if (!series) return
      const vals = ema(closes, period)
      series.setData(bars
        .map((b, i) => ({ time: toTs(b.t) as UTCTimestamp, value: vals[i] }))
        .filter((p) => p.value !== undefined) as never)
    })
    chartRef.current?.timeScale().fitContent()
  }, [bars])

  useEffect(() => {
    Object.values(maRefs.current).forEach((s) => s?.applyOptions({ visible: showMa }))
  }, [showMa])

  const view = hover ?? bars[bars.length - 1]
  const chg = view ? ((view.c - view.o) / view.o) * 100 : 0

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
        <label className="tv-toggle">
          <input type="checkbox" checked={showMa} onChange={(e) => setShowMa(e.target.checked)} />
          均线 20/60/200
        </label>
      </div>
      <div ref={box} className="tv-canvas" />
    </div>
  )
}
