import { useEffect, useRef, useState } from 'react'

type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

export default function Candles({ bars, height = 360 }: { bars: Bar[]; height?: number }) {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(900)

  useEffect(() => {
    if (!ref.current) return
    const ro = new ResizeObserver((entries) => {
      const w = entries[0].contentRect.width
      if (w > 100) setWidth(w)
    })
    ro.observe(ref.current)
    return () => ro.disconnect()
  }, [])

  if (!bars.length) return <div className="empty">没有数据</div>

  const padL = 10
  const padR = 74
  const padT = 12
  const padB = 26
  const volH = 56
  const gap = 10
  const plotW = Math.max(width - padL - padR, 120)
  const priceH = Math.max(height - padT - padB - volH - gap, 80)

  const hi = Math.max(...bars.map((b) => b.h))
  const lo = Math.min(...bars.map((b) => b.l))
  const span = hi - lo || 1
  const maxV = Math.max(...bars.map((b) => b.v)) || 1
  const bw = plotW / bars.length

  const y = (p: number) => padT + (1 - (p - lo) / span) * priceH
  const vy = (v: number) => padT + priceH + gap + volH - (v / maxV) * volH

  const ticks = Array.from({ length: 5 }, (_, i) => lo + (span * i) / 4)
  const step = Math.max(1, Math.round(bars.length / 6))

  return (
    <div ref={ref} className="candles-wrap">
      <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} className="candles">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={padL} x2={padL + plotW} y1={y(t)} y2={y(t)} stroke="#16233c" strokeWidth={1} />
            <text x={padL + plotW + 6} y={y(t) + 4} fontSize={11} fill="#7c8ca6">
              {t.toFixed(t > 100 ? 1 : 4)}
            </text>
          </g>
        ))}

        {bars.map((b, i) => {
          const up = b.c >= b.o
          const color = up ? '#26a65b' : '#e5484d'
          const x = padL + i * bw
          const bodyTop = y(Math.max(b.o, b.c))
          const bodyH = Math.max(Math.abs(y(b.o) - y(b.c)), 1)
          const wick = Math.max(bw * 0.12, 1)
          return (
            <g key={i}>
              <line x1={x + bw / 2} x2={x + bw / 2} y1={y(b.h)} y2={y(b.l)} stroke={color} strokeWidth={wick} />
              <rect x={x + bw * 0.18} y={bodyTop} width={Math.max(bw * 0.64, 1)} height={bodyH} fill={color} />
              <rect x={x + bw * 0.18} y={vy(b.v)} width={Math.max(bw * 0.64, 1)}
                    height={padT + priceH + gap + volH - vy(b.v)} fill={color} opacity={0.45} />
            </g>
          )
        })}

        <line x1={padL} x2={padL + plotW} y1={padT + priceH + gap + volH} y2={padT + priceH + gap + volH}
              stroke="#16233c" />

        {bars.map((b, i) =>
          i % step === 0 ? (
            <text key={`x${i}`} x={padL + i * bw} y={height - 8} fontSize={11} fill="#64748b">
              {b.t}
            </text>
          ) : null,
        )}

        <text x={padL + plotW + 6} y={padT + 10} fontSize={11} fill="#94a3b8">{hi.toFixed(2)}</text>
        <text x={padL + plotW + 6} y={padT + priceH} fontSize={11} fill="#94a3b8">{lo.toFixed(2)}</text>
      </svg>
    </div>
  )
}
