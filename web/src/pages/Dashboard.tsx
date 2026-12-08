import { Status, Trade } from '../api'

export default function Dashboard({ status, trades }: { status: Status | null; trades: Trade[] }) {
  const wins = trades.filter((t) => t.pnl > 0).length
  const pnl = trades.reduce((a, t) => a + t.pnl, 0)
  return (
    <>
      <div className="cards">
        <div className="card"><div className="label">权益</div><div className="value">{status ? status.equity.toFixed(2) : '-'} <small>U</small></div></div>
        <div className="card"><div className="label">持仓</div><div className="value">{status?.open_positions.length ?? 0}</div></div>
        <div className="card"><div className="label">已平仓</div><div className="value">{trades.length}</div></div>
        <div className="card"><div className="label">胜率</div><div className="value">{trades.length ? ((wins / trades.length) * 100).toFixed(1) : '0.0'}<small>%</small></div></div>
        <div className="card"><div className="label">累计盈亏</div><div className={pnl >= 0 ? 'value up' : 'value down'}>{pnl.toFixed(2)} <small>U</small></div></div>
      </div>

      <section className="panel">
        <h2>当前持仓</h2>
        <table>
          <thead><tr><th>交易对</th><th>方向</th><th>开仓价</th><th>数量</th><th>保证金</th><th>杠杆</th></tr></thead>
          <tbody>
            {(status?.open_positions ?? []).map((p, i) => (
              <tr key={i}>
                <td>{String(p.pair)}</td><td>{String(p.side)}</td>
                <td>{Number(p.entry_price).toFixed(2)}</td>
                <td>{Number(p.qty).toFixed(4)}</td>
                <td>{Number(p.margin).toFixed(0)}</td>
                <td>{Number(p.leverage).toFixed(0)}x</td>
              </tr>
            ))}
            {!status?.open_positions.length && <tr><td colSpan={6} className="empty">空仓</td></tr>}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>最近成交</h2>
        <table>
          <thead><tr><th>交易对</th><th>开仓</th><th>平仓</th><th>盈亏</th><th>原因</th></tr></thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={i}>
                <td>{t.pair}</td>
                <td>{t.entry_price.toFixed(2)}</td>
                <td>{t.exit_price.toFixed(2)}</td>
                <td className={t.pnl >= 0 ? 'up' : 'down'}>{t.pnl.toFixed(2)}</td>
                <td>{t.reason}</td>
              </tr>
            ))}
            {!trades.length && <tr><td colSpan={5} className="empty">还没有成交</td></tr>}
          </tbody>
        </table>
      </section>
    </>
  )
}
