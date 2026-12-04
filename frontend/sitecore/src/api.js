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
