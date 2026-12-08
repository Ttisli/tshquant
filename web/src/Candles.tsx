type Bar = { t: string; o: number; h: number; l: number; c: number; v: number }

export default function Candles({ bars, height = 320 }: { bars: Bar[]; height?: number }) {
  if (!bars.length) return <div className="empty">没有数据</div>
  const w = 100
  const padTop = 8
  const padBottom = 26
  const volH = 46
  const priceH = height - padTop - padBottom - volH
  const hi = Math.max(...bars.map((b) => b.h))
  const lo = Math.min(...bars.map((b) => b.l))
  const maxV = Math.max(...bars.map((b) => b.v))
  const span = hi - lo || 1
  const bw = w / bars.length

  const y = (p: number) => padTop + (1 - (p - lo) / span) * priceH
  const vy = (v: number) => padTop + priceH + volH - (v / (maxV || 1)) * volH

  return (
    <svg viewBox={`0 0 ${w} ${height}`} preserveAspectRatio="none" className="candles">
      {bars.map((b, i) => {
        const up = b.c >= b.o
        const color = up ? '#22c55e' : '#ef4444'
        const x = i * bw
        const bodyTop = y(Math.max(b.o, b.c))
        const bodyH = Math.max(Math.abs(y(b.o) - y(b.c)), 0.25)
        return (
          <g key={i}>
            <line x1={x + bw / 2} x2={x + bw / 2} y1={y(b.h)} y2={y(b.l)} stroke={color} strokeWidth={bw * 0.12} />
            <rect x={x + bw * 0.2} y={bodyTop} width={bw * 0.6} height={bodyH} fill={color} />
            <rect x={x + bw * 0.2} y={vy(b.v)} width={bw * 0.6} height={padTop + priceH + volH - vy(b.v)} fill={color} opacity={0.35} />
          </g>
        )
      })}
      <text x={0.5} y={padTop + 6} fontSize={2.6} fill="#64748b">{hi.toFixed(2)}</text>
      <text x={0.5} y={padTop + priceH} fontSize={2.6} fill="#64748b">{lo.toFixed(2)}</text>
      <text x={0.5} y={height - 2} fontSize={2.6} fill="#475569">{bars[0].t}</text>
      <text x={w - 12} y={height - 2} fontSize={2.6} fill="#475569">{bars[bars.length - 1].t}</text>
    </svg>
  )
}
