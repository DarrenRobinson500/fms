import { apiFetch, getToken, request } from '../../shared/auth'

const post = (path, payload) => request(path, { method: 'POST', body: JSON.stringify(payload ?? {}) })

// Telemetry (S10): daily KPIs per floor, the event log, the nightly exports.
export const getKpis = (floor, from, to) => request(`/api/telemetry/kpis/?floor=${floor}&from=${from}&to=${to}`)
export const computeKpis = (floor, date) => post('/api/telemetry/kpis/compute/', { floor, date })
export const getEvents = (query = '') => request(`/api/telemetry/events/${query}`)
export const getExports = () => request('/api/telemetry/exports/')

// Floors and their maps (read from the site and map APIs).
export const getFloors = () => request('/api/site/floors/')
export const getCurrentMap = (floorId) => request(`/api/map/floors/${floorId}/current/`)
export const getGraph = (versionId) => request(`/api/map/versions/${versionId}/graph/`)
export const getOpenChanges = (floorId) => request(`/api/map/changes/?floor=${floorId}&open=1`)
export const fetchGrid = (versionId) => apiFetch(`/api/map/versions/${versionId}/grid/`)

// Missions (/api/mission/).
export const getMissions = (query = '') => request(`/api/mission/missions/${query}`)
export const getStations = () => request('/api/mission/stations/')
export const askMission = (payload) => post('/api/mission/missions/', payload)
export const cancelMission = (id, reason) => post(`/api/mission/missions/${id}/cancel/`, { reason })
export const cancelAllMissions = (floor, reason) => post('/api/mission/missions/cancel-all/', { floor, reason })

// Robots, with their live state.
export const getRobots = () => request('/api/robot/robots/')

// Fleet stop, resume and alerts (/api/fleet/).
export const stopFleet = (reason = '') => post('/api/fleet/stop/', { reason })
export const getFleetStatus = () => request('/api/fleet/status/')
export const resumeRobot = (id, reason) => post(`/api/fleet/robots/${id}/resume/`, { reason })
export const setRobotPosition = (id, x, y, theta, reason) => post(`/api/fleet/robots/${id}/position/`, { x, y, theta, reason })
// Pictures from a robot's camera (DOC-0014; needs operator.robot_camera): ask for one, the last day's without the
// pictures themselves, and one with its picture (each look is audited).
export const askRobotImage = (id) => post(`/api/fleet/robots/${id}/images/`)
export const getRobotImages = (id) => request(`/api/fleet/robots/${id}/images/`)
export const getRobotImage = (imageId) => request(`/api/fleet/robot-images/${imageId}/`)
export const resumeAll = (reason) => post('/api/fleet/resume/', { reason })
export const resumeFloor = (id, reason) => post(`/api/fleet/floors/${id}/resume/`, { reason })
export const getAlerts = (state = 'open') => request(`/api/fleet/alerts/?state=${state}&page_size=200`)
export const acknowledgeAlert = (id) => post(`/api/fleet/alerts/${id}/acknowledge/`)

// Test pause (development and simulation only): everything, time included.
export const getPause = () => request('/api/sim/pause/')
export const setPause = (paused) => post('/api/sim/pause/', { paused })

// The live simulator run going now, and stopping it (needs site.simulations).
export const getLiveRun = () => request('/api/sim/runs/live/')
export const stopSimRun = (id) => post(`/api/sim/runs/${id}/stop/`)
export const setSimSpeed = (id, speed) => post(`/api/sim/runs/${id}/speed/`, { speed })

// The live map's feed (read-only): robots twice a second, traffic, missions, alerts and fleet stops.
export const feedUrl = (floorId) => {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}/ws/fleet/${floorId}/?token=${encodeURIComponent(getToken() || '')}`
}

export const MISSION_KINDS = [['transport', 'Transport'], ['uv_surface', 'UV surface clean']]
export const PRIORITIES = [['emergency', 'Emergency'], ['high', 'High'], ['normal', 'Normal'], ['low', 'Low']]
