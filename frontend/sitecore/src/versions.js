// A floor's map versions as the API lists them: drafts first (newest first), then published ones, highest number first.

// The published version robots use is Published; those it replaced are Superseded.
export const statusOf = (v) => (v.status === 'draft' ? 'Draft' : v.is_current ? 'Published' : 'Superseded')

// The number a draft would get if it were published now.
export const nextNumber = (versions) => Math.max(0, ...versions.map(v => v.number || 0)) + 1

// The latest of each status, in order of number: [{ version, number, status }]. A draft has no number until it is
// published, so it is shown with the one it would get.
export function tablets(versions) {
  const next = nextNumber(versions)
  return ['Superseded', 'Published', 'Draft']
    .map(status => ({ status, version: versions.find(v => statusOf(v) === status) }))
    .filter(t => t.version)
    .map(t => ({ ...t, number: t.version.number || next }))
    .sort((a, b) => a.number - b.number)
}

// Every version, in order of number, as tablets: [{ version, number, status }].
export function allTablets(versions) {
  const next = nextNumber(versions)
  return versions.map(version => ({ version, number: version.number || next, status: statusOf(version) }))
    .sort((a, b) => a.number - b.number)
}

// Whether a draft was started from a version other than the one now published: publishing it would undo what was
// published since.
export function isBehind(draft, versions) {
  const current = versions.find(v => v.is_current)
  if (!current) return false
  let from = draft
  while (from?.status === 'draft') from = versions.find(v => v.id === from.based_on)
  return from?.id !== current.id
}
