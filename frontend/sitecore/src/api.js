import { request } from '../../shared/auth'

const BASE = '/api/site'
const send = (method) => (path, payload) => request(BASE + path, { method, body: JSON.stringify(payload ?? {}) })
const post = send('POST')
const patch = send('PATCH')

export const getSites = () => request(`${BASE}/sites/`)
export const createSite = (payload) => post('/sites/', payload)
export const updateSite = (id, payload) => patch(`/sites/${id}/`, payload)

export const getFloors = (siteId) => request(`${BASE}/floors/?site=${siteId}`)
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
export const getRobotModels = () => request('/api/robot/models/')
export const createRobotModel = (payload) => request('/api/robot/models/', { method: 'POST', body: JSON.stringify(payload) })
export const updateRobotModel = (id, payload) => request(`/api/robot/models/${id}/`, { method: 'PATCH', body: JSON.stringify(payload) })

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
export const newDraft = (versionId, reason) => mapPost(`/versions/${versionId}/draft/`, { reason })
export const deleteDraft = (versionId) => request(`${MAP}/versions/${versionId}/`, { method: 'DELETE' })
export const getGraph = (versionId) => request(`${MAP}/versions/${versionId}/graph/`)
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
export const getScenarios = () => request('/api/sim/scenarios/')
export const getRuns = () => request('/api/sim/runs/')
export const startRun = (payload) => request('/api/sim/runs/', { method: 'POST', body: JSON.stringify(payload) })
export const stopRun = (id) => request(`/api/sim/runs/${id}/stop/`, { method: 'POST', body: '{}' })
