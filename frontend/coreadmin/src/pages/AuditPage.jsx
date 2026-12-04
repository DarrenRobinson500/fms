import { useEffect, useState } from 'react'
import { ErrorText, inputCls, linkButtonCls } from '../../../shared/AppShell'
import * as api from '../api'

// The audit log (FMS-AUD-01): every change anyone has made, newest first. Administrators only.

const show = (value) => (value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value))

function Changes({ before, after }) {
  const keys = [...new Set([...Object.keys(before || {}), ...Object.keys(after || {})])]
  if (!keys.length) return <span className="text-subtle">-</span>
  return (
    <ul className="space-y-0.5">
      {keys.map(k => (
        <li key={k}>
          <span className="text-muted">{k}:</span>{' '}
          {before && k in before && <span className="line-through text-subtle mr-1">{show(before[k])}</span>}
          {after && k in after && <span>{show(after[k])}</span>}
        </li>
      ))}
    </ul>
  )
}

export default function AuditPage() {
  const [filter, setFilter] = useState({ object_type: '', page: 1 })
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.getAudit(filter).then(res => (res.ok ? (setData(res.data), setError('')) : setError(res.error)))
  }, [filter])

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3 text-sm">
        <label className="text-muted">Record type
          <select aria-label="Record type" className={`${inputCls} ml-2`} value={filter.object_type}
            onChange={e => setFilter({ object_type: e.target.value, page: 1 })}>
            <option value="">All</option>
            {['core.user', 'core.function', 'site.site', 'site.floor', 'site.station'].map(t => <option key={t}>{t}</option>)}
          </select>
        </label>
        {data && <span className="text-muted">{data.count} changes</span>}
      </div>
      <ErrorText error={error} />
      {data && (
        <table className="w-full bg-surface border border-border rounded-lg text-sm text-primary">
          <thead className="text-left text-muted">
            <tr><th className="p-2">When</th><th>Who</th><th>Did</th><th>To</th><th>Changes</th><th>Reason</th></tr>
          </thead>
          <tbody>
            {data.results.map(row => (
              <tr key={row.id} className="border-t border-border align-top">
                <td className="p-2 whitespace-nowrap">{new Date(row.at).toLocaleString('en-AU', { timeZone: 'Australia/Sydney' })}</td>
                <td>{row.user?.email || 'System'}</td>
                <td>{row.action}</td>
                <td>{row.object_repr} <span className="text-subtle">({row.object_type})</span></td>
                <td><Changes before={row.before} after={row.after} /></td>
                <td>{row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data && (
        <div className="flex gap-4">
          {data.previous && <button className={linkButtonCls} onClick={() => setFilter({ ...filter, page: filter.page - 1 })}>Newer</button>}
          {data.next && <button className={linkButtonCls} onClick={() => setFilter({ ...filter, page: filter.page + 1 })}>Older</button>}
        </div>
      )}
    </div>
  )
}
