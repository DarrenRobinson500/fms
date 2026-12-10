import { useEffect } from 'react'

// A question before something that can't be undone: what will happen, then Confirm or Cancel. Escape cancels.
export default function ConfirmDialog({ title, message, confirmLabel = 'Confirm', busyLabel = 'Working…', busy = false,
                                        error = '', danger = false, canConfirm = true, onConfirm, onCancel, children }) {
  useEffect(() => {
    const key = e => { if (e.key === 'Escape') onCancel() }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onCancel])
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      <div className="absolute inset-0 bg-black/40" onClick={onCancel} />
      <div role="dialog" aria-modal="true" aria-label={title} className="relative bg-white rounded-xl shadow-xl w-full max-w-md p-5 space-y-3">
        <h2 className="text-base font-semibold text-primary">{title}</h2>
        {message && <p className="text-sm text-primary">{message}</p>}
        {children}
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onCancel} className="px-3 py-1.5 text-sm rounded border border-border text-muted hover:text-primary">
            Cancel
          </button>
          <button type="button" onClick={onConfirm} disabled={busy || !canConfirm}
            className={`px-3 py-1.5 text-sm rounded text-white disabled:opacity-50 ${danger ? 'bg-danger hover:opacity-90' : 'bg-primary hover:opacity-90'}`}>
            {busy ? busyLabel : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
