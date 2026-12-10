import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ErrorText, buttonCls, inputCls } from '../../../shared/AppShell'
import useTitle from '../../../shared/useTitle'
import { createDocument, listDocuments } from '../api'

// Every document, by reference, searched by reference and title. Anyone with docs.documents adds one.
export default function DocumentsPage({ canCreate }) {
  useTitle('Documents · Fleet')
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [docs, setDocs] = useState(null)
  const [error, setError] = useState('')
  const [title, setTitle] = useState('')
  const [adding, setAdding] = useState(false)

  useEffect(() => {
    const t = setTimeout(() => listDocuments(q).then(res => {
      if (res.ok) setDocs(res.data)
      else setError(res.error)
    }), q ? 250 : 0)
    return () => clearTimeout(t)
  }, [q])

  const add = async e => {
    e.preventDefault()
    setAdding(true)
    const res = await createDocument(title)
    setAdding(false)
    if (!res.ok) { setError(res.error); return }
    navigate(`/documents/${res.data.id}`)
  }

  return (
    <div className="max-w-4xl space-y-4">
      <div className="flex items-center justify-between gap-4">
        <input type="search" value={q} onChange={e => setQ(e.target.value)} placeholder="Search by reference or title"
          aria-label="Search documents" className={`${inputCls} w-80`} />
        {canCreate && (
          <form onSubmit={add} className="flex items-center gap-2">
            <input value={title} onChange={e => setTitle(e.target.value)} placeholder="Title of a new document"
              aria-label="New document title" className={`${inputCls} w-72`} />
            <button type="submit" disabled={adding || !title.trim()} className={buttonCls}>New document</button>
          </form>
        )}
      </div>
      <ErrorText error={error} />
      {docs === null ? <p className="text-sm text-muted">Loading…</p> : docs.length === 0 ? (
        <p className="text-sm text-muted">{q ? 'No document matches.' : 'No documents yet.'}</p>
      ) : (
        <table className="w-full text-sm bg-surface border border-border rounded">
          <thead className="text-left text-muted">
            <tr><th className="px-3 py-2 font-medium">Reference</th><th className="px-3 py-2 font-medium">Title</th>
              <th className="px-3 py-2 font-medium">Author</th><th className="px-3 py-2 font-medium">Published</th>
              <th className="px-3 py-2 font-medium">Last changed</th></tr>
          </thead>
          <tbody>
            {docs.map(d => (
              <tr key={d.id} className="border-t border-border">
                <td className="px-3 py-2 font-mono text-xs">{d.reference}</td>
                <td className="px-3 py-2"><Link to={`/documents/${d.id}`} className="text-accent hover:underline">{d.title}</Link></td>
                <td className="px-3 py-2 text-muted">{d.author.name}</td>
                <td className="px-3 py-2 text-muted">{d.published ? 'Yes' : 'Not yet'}</td>
                <td className="px-3 py-2 text-muted">{new Date(d.updated_at).toLocaleString('en-AU')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
