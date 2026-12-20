import { request } from '../../shared/auth'

const BASE = '/api/site'
const send = (method) => (path, payload) => request(BASE + path, { method, body: JSON.stringify(payload ?? {}) })
const post = send('POST')
const patch = send('PATCH')

export const getSites = () => request(`${BASE}/sites/`)
// Site files (apps.site.site_file): export, then import by plan and apply.
export const siteFileUrl = (siteId) => `${BASE}/sites/${siteId}/file/`
export const planSiteFile = (yaml) => request(`${BASE}/site-file/plan/`, { method: 'POST', body: JSON.stringify({ yaml }) })
export const applySiteFile = (yaml, token) =>
  request(`${BASE}/site-file/apply/`, { method: 'POST', body: JSON.stringify({ yaml, token }) })
export const createSite = (payload) => post('/sites/', payload)
export const updateSite = (id, payload) => patch(`/sites/${id}/`, payload)

export const getFloors = (siteId) => request(`${BASE}/floors/?site=${siteId}`)
export const getAllFloors = () => request(`${BASE}/floors/`)
export const createFloor = (payload) => post('/floors/', payload)
export const updateFloor = (id, payload) => patch(`/floors/${id}/`, payload)

export const getStations = (floorId) => request(`${BASE}/stations/?floor=${floorId}`)
export const createStation = (payload) => post('/stations/', payload)
export const updateStation = (id, payload) => patch(`/stations/${id}/`, payload)

export const STATION_KINDS = [
  ['pickup', 'Pickup'],
  ['dropoff', 'Drop-off'],
  ['charger', 'Charger'],
  ['parking', 'Parking'],
  ['swap', 'Swap station'],
]

// Robot models (/api/robot/).
// Robot models as the fleet uses them: each the latest published version of its document (CONVENTIONS 159). They are
// changed as documents (the calls below, kind robot_model); charge levels have a quick change of their own.
export const getRobotModels = () => request('/api/robot/models/')
export const setChargeLevels = (key, charge, reason) =>
  request(`/api/sim/robot-models/${encodeURIComponent(key)}/charge/`, { method: 'POST', body: JSON.stringify({ charge, reason }) })
export const ROBOT_MODELS_DOWNLOAD = '/api/sim/robot-models/download-all/'

// Maps (/api/map/).
const MAP = '/api/map'
const mapPost = (path, payload) => request(MAP + path, { method: 'POST', body: JSON.stringify(payload ?? {}) })
export const getVersions = (floorId) => request(`${MAP}/versions/?floor=${floorId}`)
export const getCurrent = (floorId) => request(`${MAP}/floors/${floorId}/current/`)
export const uploadVersion = (floorId, yamlFile, imageFile, reason) => {
  const form = new FormData()
  form.append('floor', floorId)
  form.append('yaml', yamlFile)
  form.append('image', imageFile)
  form.append('reason', reason)
  return request(`${MAP}/versions/`, { method: 'POST', body: form })
}
// A draft for a floor not scanned yet, and the scan put into a draft later (its route graph stays).
export const startWithoutScan = (floorId, reason) => mapPost('/versions/', { floor: floorId, without_scan: true, reason })
export const putGrid = (versionId, yamlFile, imageFile, reason) => {
  const form = new FormData()
  form.append('yaml', yamlFile)
  form.append('image', imageFile)
  form.append('reason', reason)
  return request(`${MAP}/versions/${versionId}/grid/`, { method: 'PUT', body: form })
}
// The picture of a floor shown behind its map (apps.map.models.FloorPlan).
export const getPlan = (floorId) => request(`${MAP}/floors/${floorId}/plan/`)
export const planImageUrl = (floorId, sha256) => `${MAP}/floors/${floorId}/plan/image/?v=${sha256}`
export const putPlan = (floorId, file) => {
  const form = new FormData()
  form.append('file', file)
  return request(`${MAP}/floors/${floorId}/plan/`, { method: 'PUT', body: form })
}
export const alignPlan = (floorId, alignment) =>
  request(`${MAP}/floors/${floorId}/plan/`, { method: 'PATCH', body: JSON.stringify(alignment) })
export const deletePlan = (floorId) => request(`${MAP}/floors/${floorId}/plan/`, { method: 'DELETE' })
export const newDraft = (versionId, reason) => mapPost(`/versions/${versionId}/draft/`, { reason })
export const deleteDraft = (versionId, reason = '') => request(`${MAP}/versions/${versionId}/`, {
  method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason }) })
export const getGraph = (versionId) => request(`${MAP}/versions/${versionId}/graph/`)
// A new draft scenario on this version's floor, to try it in the simulator (CONVENTIONS 160).
export const tryInScenario = (versionId, name) =>
  request(`${MAP}/versions/${versionId}/try-in-scenario/`, { method: 'POST', body: JSON.stringify({ name }) })
// The route graph as the editor's YAML (written as a simulator floor writes its graph).
export const getGraphYaml = (versionId) => request(`${MAP}/versions/${versionId}/graph/yaml/`)
export const putGraphYaml = (versionId, yaml, reason) =>
  request(`${MAP}/versions/${versionId}/graph/yaml/`, { method: 'PUT', body: JSON.stringify({ yaml, reason }) })
export const checkGraphYaml = (versionId, yaml) =>
  request(`${MAP}/versions/${versionId}/graph/yaml/check/`, { method: 'POST', body: JSON.stringify({ yaml }) })
export const putGraph = (versionId, graph, reason) =>
  request(`${MAP}/versions/${versionId}/graph/`, { method: 'PUT', body: JSON.stringify({ graph, reason }) })
export const getChecks = (versionId) => request(`${MAP}/versions/${versionId}/checks/`)
export const publish = (versionId, reason, acknowledgeWarnings) =>
  mapPost(`/versions/${versionId}/publish/`, { reason, acknowledge_warnings: acknowledgeWarnings })
export const rollback = (floorId, versionId, reason) => mapPost(`/floors/${floorId}/rollback/`, { version: versionId, reason })
export const gridUrl = (versionId) => `${MAP}/versions/${versionId}/grid/`

// Map changes (S9): what robots saw, and deciding on it.
export const getChanges = (floorId, open) => request(`${MAP}/changes/?floor=${floorId}${open ? '&open=1' : ''}`)
export const getChange = (id) => request(`${MAP}/changes/${id}/`)
export const approveChange = (id, acknowledgeWarnings, reason = '') =>
  mapPost(`/changes/${id}/approve/`, { acknowledge_warnings: acknowledgeWarnings, reason })
export const rejectChange = (id, reason) => mapPost(`/changes/${id}/reject/`, { reason })
export const clearChange = (id, reason) => mapPost(`/changes/${id}/clear/`, { reason })
export const getStaleness = (floorId) => request(`${MAP}/floors/${floorId}/staleness/`)

// Robots (/api/robot/robots/): each comes with `live` (online, battery, pose...) from Redis.
export const getRobots = () => request('/api/robot/robots/')
export const registerRobot = (payload) => request('/api/robot/robots/', { method: 'POST', body: JSON.stringify(payload) })
export const setMaintenance = (id, maintenance, reason) =>
  request(`/api/robot/robots/${id}/maintenance/`, { method: 'POST', body: JSON.stringify({ maintenance, reason }) })
export const getUnregistered = () => request('/api/robot/robots/unregistered/')
export const getRobotEvents = (id) => request(`/api/robot/robots/${id}/events/?page_size=20`)

// Simulator (S4).
export const getRuns = () => request('/api/sim/runs/')
export const startRun = (payload) => request('/api/sim/runs/', { method: 'POST', body: JSON.stringify(payload) })
export const getRun = (id) => request(`/api/sim/runs/${id}/`)
export const getLiveRun = () => request('/api/sim/runs/live/')
export const stopRun = (id) => request(`/api/sim/runs/${id}/stop/`, { method: 'POST', body: '{}' })
export const deleteRun = (id) => request(`/api/sim/runs/${id}/`, { method: 'DELETE' })
export const clearRuns = () => request('/api/sim/runs/', { method: 'DELETE' })
export const getRunReport = (id) => request(`/api/sim/runs/${id}/report/`)

// Scenarios (the Scenarios page) and robot models (the Robot models page): each kind has the same calls. Site ones have a draft
// (editable, and usable) and published versions (never change); the library is read-only.
const KIND_PATHS = { scenario: 'scenarios', robot_model: 'robot-models' }
const base = (kind = 'scenario') => `/api/sim/${KIND_PATHS[kind]}`
const enc = encodeURIComponent
export const listDocuments = (kind) => request(`${base(kind)}/`)
export const getSchemas = () => request('/api/sim/schemas/')
export const getGraphSchema = () => request(`${MAP}/graph-schema/`)
export const getScenario = (name, kind) => request(`${base(kind)}/${enc(name)}/`)
export const createScenario = (payload, kind) => request(`${base(kind)}/`, { method: 'POST', body: JSON.stringify(payload) })
// base: the draft_sha256 last had; the server answers 409 if someone else has saved since.
export const saveScenarioDraft = (name, yaml, kind, sha) =>
  request(`${base(kind)}/${enc(name)}/draft/`, { method: 'PUT', body: JSON.stringify({ yaml, base: sha }) })
export const publishScenario = (name, yaml, reason, kind) =>
  request(`${base(kind)}/${enc(name)}/publish/`, { method: 'POST', body: JSON.stringify({ yaml, reason }) })
export const getScenarioVersion = (name, number, kind) => request(`${base(kind)}/${enc(name)}/versions/${number}/`)
export const checkScenario = (yaml, name, kind) =>
  request(`${base(kind)}/check/`, { method: 'POST', body: JSON.stringify({ yaml, name }) })
export const scenarioDownloadUrl = (name, version, kind) =>
  `${base(kind)}/${enc(name)}/download/${version ? `?version=${version}` : ''}`

// Scanning a floor with a robot (apps.map.scans): the draft's scans and the robots that could scan, starting one,
// its live view, and resume, finish or throw away.
export const getScans = (versionId) => request(`${MAP}/versions/${versionId}/scans/`)
export const startScan = (versionId, payload) => mapPost(`/versions/${versionId}/scans/`, payload)
export const getScan = (scanId) => request(`${MAP}/scans/${scanId}/`)
export const scanAction = (scanId, action, reason = '') => mapPost(`/scans/${scanId}/${action}/`, { reason })
// A goal for a scanning robot (ICD Draft 6): { goal: 'toward', x, y } on the map so far, or { goal: 'start' }.
export const scanGoal = (scanId, body) => mapPost(`/scans/${scanId}/goal/`, body)
// A finished re-scan's differences: accepted, rejected or pending again (the draft's grid follows the accepted ones).
export const decideScan = (scanId, ids, decision, reason = '') => mapPost(`/scans/${scanId}/decide/`, { ids, decision, reason })
