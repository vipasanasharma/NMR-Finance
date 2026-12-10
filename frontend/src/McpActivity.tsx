import { useEffect, useRef, useState } from 'react'

type Request = (path: string, options?: RequestInit) => Promise<any>
type Item = { id: number; created_at: string; actor: string; employee_id: string | null; service: string; outcome: string;
  reason: string; request_id: string; channel: 'MCP' | 'API'; principal: 'employee' | 'hr' | 'policy' | 'other' }

const SERVICE: Record<string, string> = { stock: 'Shareholding', pension: 'Corporate DC', equity: 'Equity', custody: 'Custody',
  wellness: 'Wellness', nisa: 'Workplace NISA', zaikei: 'Zaikei', 'mcp-access': 'Master switch' }
const label = (s: string) => s.startsWith('hr:') ? `HR · ${SERVICE[s.slice(3)] || s.slice(3)}` : SERVICE[s] || s
const time = (v: string) => v.replace('T', ' ').slice(11, 19)

export default function McpActivity({ tenant, request, services }: { tenant: string; request: Request; services: { service: string; title: string; effective_enabled: boolean }[] }) {
  const [items, setItems] = useState<Item[]>([])
  const [live, setLive] = useState(true)
  const [fresh, setFresh] = useState<Set<number>>(new Set())
  const [error, setError] = useState('')
  const last = useRef(0)

  useEffect(() => { setItems([]); last.current = 0 }, [tenant])
  useEffect(() => {
    let stop = false
    async function poll() {
      try {
        const data = await request(`/api/v2/admin/mcp-activity?tenantId=${tenant}&after_id=${last.current}`)
        if (stop) return
        if (data.items.length) {
          const isFirst = last.current === 0
          last.current = data.last_id
          setItems(prev => [...data.items, ...prev].slice(0, 150))
          if (!isFirst) {
            const ids = new Set<number>(data.items.map((i: Item) => i.id))
            setFresh(ids); setTimeout(() => setFresh(new Set()), 2500)
          }
        }
        setError('')
      } catch (e) { setError((e as Error).message) }
    }
    poll()
    const timer = live ? setInterval(poll, 2500) : undefined
    return () => { stop = true; if (timer) clearInterval(timer) }
  }, [tenant, request, live])

  const recent = items.filter(i => i.principal !== 'policy')
  const mcp = recent.filter(i => i.channel === 'MCP')
  const denied = recent.filter(i => i.outcome === 'denied')
  const hr = recent.filter(i => i.principal === 'hr')
  return <>
    <div className="mcp-hero">
      <div><span className="eyebrow">NMR WORKPLACE FINANCE MCP SERVER</span><h2>Streamable HTTP · <code>http://127.0.0.1:8000/mcp</code></h2>
        <p>Every tool call from a corporate client's agent is checked against the tenant master switch, the service switch, employee eligibility or the aggregate-only HR rule, and then audited here.</p></div>
      <button className={live ? 'primary' : ''} onClick={() => setLive(!live)}>{live ? '● Live' : 'Paused'}</button>
    </div>
    <div className="metrics">
      <div className="metric"><span>External calls (shown)</span><strong>{recent.length}</strong><small>{mcp.length} via MCP</small></div>
      <div className="metric"><span>Denied by policy</span><strong>{denied.length}</strong><small>switches or eligibility</small></div>
      <div className="metric"><span>HR aggregate calls</span><strong>{hr.length}</strong><small>corporate_admin principal</small></div>
      <div className="metric"><span>Services externally on</span><strong>{services.filter(s => s.effective_enabled).length} / {services.length}</strong><small>{services.filter(s => !s.effective_enabled).map(s => s.title).join(', ') || 'all enabled'}</small></div>
    </div>
    {error && <div className="error">{error}</div>}
    <section className="section"><div className="section-heading"><h2>Live call log</h2><span>Refreshes every 2.5 s · newest first</span></div>
      {!items.length ? <p className="empty">No external calls yet. Ask the Toyota assistant a question.</p> :
      <div className="table-wrap"><table className="mcp-log"><thead><tr><th>Time (UTC)</th><th>Channel</th><th>Principal</th><th>Service</th><th>Outcome</th><th>Reason</th><th>Request ID</th></tr></thead>
        <tbody>{items.map(i => <tr key={i.id} className={`${fresh.has(i.id) ? 'fresh' : ''} ${i.outcome}`}>
          <td>{time(i.created_at)}</td>
          <td><span className={`pill ${i.channel === 'MCP' ? 'mcp' : 'api'}`}>{i.principal === 'policy' ? 'Console' : i.channel}</span></td>
          <td>{i.principal === 'hr' ? <><span className="pill hr">HR</span> {i.actor.replace('corporate:', '')}</> : i.principal === 'employee' ? <><span className="pill emp">Employee</span> {i.employee_id}</> : i.actor}</td>
          <td>{label(i.service)}</td>
          <td><span className={`status ${i.outcome === 'permitted' ? 'on' : i.outcome === 'denied' ? 'off' : ''}`}>{i.outcome.toUpperCase()}</span></td>
          <td>{i.reason}</td>
          <td><code>{i.request_id}</code></td>
        </tr>)}</tbody></table></div>}
    </section>
  </>
}
