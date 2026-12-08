import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'

type Request = (path: string, options?: RequestInit) => Promise<any>
const yen = (value: number | null | undefined) => value == null ? '—' : `¥${Math.round(value).toLocaleString('en-US')}`

function Metrics({ entries }: { entries: [string, string, string?][] }) {
  return <div className="metrics">{entries.map(([label, value, detail]) => <div className="metric" key={label}><span>{label}</span><strong>{value}</strong>{detail && <small>{detail}</small>}</div>)}</div>
}
function Table({ columns, rows }: { columns: string[]; rows: ReactNode[][] }) {
  if (!rows.length) return <p className="empty">No records match this view.</p>
  return <div className="table-wrap"><table><thead><tr>{columns.map(c => <th key={c}>{c}</th>)}</tr></thead><tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => <td key={j}>{v}</td>)}</tr>)}</tbody></table></div>
}
function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return <section className="section"><div className="section-heading"><h2>{title}</h2>{note && <span>{note}</span>}</div>{children}</section>
}
function Bar({ percent }: { percent: number }) {
  return <span className="jp-bar"><i style={{ width: `${Math.min(100, percent)}%` }} className={percent >= 91 ? 'full' : ''}/></span>
}

function useOps(path: string, request: Request) {
  const [data, setData] = useState<any>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    setData(null); setError('')
    request(path).then(setData).catch(e => setError(e.message))
  }, [path, request])
  return { data, error }
}

export function NisaOperations({ tenant, request }: { tenant: string; request: Request }) {
  const { data, error } = useOps(`/api/v2/admin/tenants/${tenant}/nisa/operations`, request)
  const [search, setSearch] = useState('')
  if (error) return <div className="error">{error}</div>
  if (!data) return <div className="loading">Loading Workplace NISA records…</div>
  const items = data.items.filter((r: any) => !search || `${r.employee_id} ${r.display_name} ${r.nisa_account_id}`.toLowerCase().includes(search.toLowerCase()))
  return <>
    <div className="notice jp-notice"><strong>Workplace Tsumitate NISA (職場つみたてNISA)</strong> · Annual tsumitate quota ¥1,200,000 · growth quota ¥2,400,000 · lifetime ¥18,000,000 (growth ≤ ¥12,000,000). Payroll deduction with employer incentive. {data.policy}</div>
    <Metrics entries={[
      ['Participants', `${data.participants}`, `of ${data.eligible_employees} employees · ${data.participation_percent}%`],
      ['Payroll invested YTD', yen(data.payroll_ytd_jpy), 'employee + incentive'],
      ['Assets in NISA', yen(data.assets_jpy), 'market value, tax-free'],
      ['At annual tsumitate limit', `${data.at_annual_limit}`, '≥ 91% of ¥1.2M used'],
    ]}/>
    <Section title="NISA accounts" note={`${items.length} shown · as of ${data.as_of}`}>
      <div className="jp-toolbar"><input placeholder="Search name, employee ID or NISA account ID" value={search} onChange={e => setSearch(e.target.value)}/></div>
      <Table columns={['NISA account ID', 'Participant', 'Status', 'Monthly payroll', 'Employer incentive', 'Tsumitate used YTD', 'Quota used', 'Market value']}
        rows={items.map((r: any) => [<code>{r.nisa_account_id}</code>, <>{r.display_name}<br/><small>{r.employee_id}</small></>, r.status,
          yen(r.monthly_payroll_jpy), yen(r.employer_incentive_jpy), yen(r.tsumitate_used_ytd_jpy),
          <span className="jp-util"><Bar percent={r.utilisation_percent}/>{r.utilisation_percent}%</span>, yen(r.market_value_jpy)])}/>
    </Section>
  </>
}

export function ZaikeiOperations({ tenant, request }: { tenant: string; request: Request }) {
  const { data, error } = useOps(`/api/v2/admin/tenants/${tenant}/zaikei/operations`, request)
  if (error) return <div className="error">{error}</div>
  if (!data) return <div className="loading">Loading Zaikei records…</div>
  return <>
    <div className="notice jp-notice"><strong>Zaikei savings (財形貯蓄)</strong> · General Zaikei is taxable; housing and pension Zaikei are tax-free up to ¥5,500,000 combined. {data.policy}</div>
    <Metrics entries={[['Savers', `${data.participants}`, 'employees with any Zaikei account'],
      ...data.by_type.map((t: any) => [t.label, yen(t.balance_jpy), `${t.accounts} accounts · ${yen(t.monthly_deduction_jpy)}/month`] as [string, string, string])]}/>
    <Section title="Zaikei accounts" note={`${data.items.length} accounts · as of ${data.as_of}`}>
      <Table columns={['Account', 'Participant', 'Type', 'Monthly deduction', 'Balance', 'Status']}
        rows={data.items.map((r: any) => [<code>{r.account_id}</code>, <>{r.display_name}<br/><small>{r.employee_id}</small></>,
          r.type, yen(r.monthly_deduction_jpy), yen(r.balance_jpy), r.status])}/>
    </Section>
  </>
}

export function DcProfilePanel({ tenant, request }: { tenant: string; request: Request }) {
  const { data, error } = useOps(`/api/v2/admin/tenants/${tenant}/pension/dc-profiles`, request)
  const [open, setOpen] = useState(false)
  if (error || !data) return null
  return <section className="section jp-dc">
    <div className="section-heading"><h2>Corporate DC (企業型DC) · matching &amp; iDeCo</h2><span>Monthly limit {yen(data.dc_monthly_limit_jpy)} · as of {data.as_of}</span></div>
    <Metrics entries={[
      ['DC participants', `${data.participants}`],
      ['Matching contributions (マッチング拠出)', `${data.matching_members}`, `${yen(data.matching_monthly_total_jpy)}/month`],
      ['iDeCo members', `${data.ideco_members}`, 'no matching; within combined limit'],
      ['iDeCo+ (中小事業主掛金納付制度)', data.policy?.ideco_plus_eligible ? 'Eligible' : 'Not eligible', data.policy?.headcount_band],
    ]}/>
    {data.policy && <p className="jp-reason">{data.policy.ideco_plus_reason}</p>}
    <button className="jp-link" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'} participant DC profiles</button>
    {open && <Table columns={['Participant', 'Employer / month', 'Matching / month', 'iDeCo', 'Headroom / month']}
      rows={data.items.map((r: any) => [<>{r.display_name}<br/><small>{r.employee_id}</small></>, yen(r.employer_monthly_jpy),
        yen(r.matching_monthly_jpy), r.ideco_enrolled ? yen(r.ideco_monthly_jpy) : '—', yen(r.headroom_monthly_jpy)])}/>}
  </section>
}
