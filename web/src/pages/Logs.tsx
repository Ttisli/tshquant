import { useEffect, useRef, useState } from 'react'
import { LogLine, api } from '../api'

export default function Logs({ live }: { live: LogLine[] }) {
  const [lines, setLines] = useState<LogLine[]>([])
  const [only, setOnly] = useState('')
  const boxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    api.logs().then((rows) => {
      const map = new Map<number, LogLine>()
      rows.forEach((l) => map.set(l.seq, l))
      setLines([...map.values()].sort((a, b) => a.seq - b.seq))
    }).catch(() => undefined)
  }, [])

  useEffect(() => {
    if (!live.length) return
    setLines((prev) => {
      const map = new Map<number, LogLine>()
      prev.forEach((l) => map.set(l.seq, l))
      live.forEach((l) => map.set(l.seq, l))      // 按 seq 去重，重复推送不会重复显示
      return [...map.values()].sort((a, b) => a.seq - b.seq).slice(-500)
    })
  }, [live])

  useEffect(() => {
    boxRef.current?.scrollTo({ top: boxRef.current.scrollHeight })
  }, [lines])

  const filtered = only ? lines.filter((l) => l.level === only) : lines

  return (
    <section className="panel">
      <div className="panel-head">
        <h2>运行日志</h2>
        <div className="row">
          <select value={only} onChange={(e) => setOnly(e.target.value)}>
            <option value="">全部级别</option>
            <option value="INFO">INFO</option>
            <option value="WARNING">WARNING</option>
            <option value="ERROR">ERROR</option>
          </select>
        </div>
      </div>
      <div className="log-wrap"><div className="logbox" ref={boxRef}>
        {filtered.map((l, i) => (
          <div className={`logline ${l.level.toLowerCase()}`} key={i}>
            <span className="logts">{l.ts}</span>
            <span className="loglevel">{l.level}</span>
            <span className="logmsg">{l.message}</span>
          </div>
        ))}
        {!filtered.length && <div className="empty">暂无日志</div>}
      </div></div>
    </section>
  )
}
