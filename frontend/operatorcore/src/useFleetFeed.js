import { useEffect, useState } from 'react'
import { feedUrl } from './api'

export const RECONNECT_MS = 2000
const EMPTY = { robots: [], traffic: {}, missions: [], alerts: [], stopped: [], at: null }

// The live feed for one floor: what the server last sent of each kind, and whether it is connected.
// Reconnects after a drop; a close for want of sign-in or access is not retried.
export function useFleetFeed(floorId) {
  const [feed, setFeed] = useState({ ...EMPTY, connected: false, refused: null })
  useEffect(() => {
    if (!floorId) return undefined
    let socket = null
    let timer = null
    let live = true
    setFeed({ ...EMPTY, connected: false, refused: null })
    const open = () => {
      socket = new WebSocket(feedUrl(floorId))
      socket.onopen = () => live && setFeed(f => ({ ...f, connected: true }))
      socket.onmessage = (event) => {
        if (!live) return
        const msg = JSON.parse(event.data)
        setFeed(f => {
          if (msg.type === 'robots') return { ...f, robots: msg.robots, at: msg.at }
          if (msg.type === 'traffic') return { ...f, traffic: msg.robots }
          if (msg.type === 'missions') return { ...f, missions: msg.missions }
          if (msg.type === 'alerts') return { ...f, alerts: msg.alerts }
          if (msg.type === 'fleet') return { ...f, stopped: msg.stopped }
          return f
        })
      }
      socket.onclose = (event) => {
        if (!live) return
        const refused = { 4401: 'Your sign-in has expired.', 4403: "Your functions don't include Operator.",
          4404: 'That floor does not exist.' }[event.code]
        setFeed(f => ({ ...f, connected: false, refused: refused || null }))
        if (!refused) timer = setTimeout(open, RECONNECT_MS)
      }
    }
    open()
    return () => {
      live = false
      clearTimeout(timer)
      if (socket) socket.close()
    }
  }, [floorId])
  return feed
}

// What a robot is doing, in a word or two, from its live state.
export function robotState(r) {
  // Scanning a floor (ICD Draft 4): a person with it has the joystick, and it may pass through Wi-Fi dead spots.
  if (!r.online) return r.operating_mode === 'TEACHIN' ? { label: 'Scanning a floor (out of touch)', tone: 'muted' } : { label: 'Offline', tone: 'muted' }
  if (r.e_stop && r.e_stop !== 'NONE') return { label: 'E-stop', tone: 'danger' }
  if ((r.errors || []).some(e => e.level === 'FATAL')) return { label: 'Fault', tone: 'danger' }
  if (r.stopped) return { label: 'Stopped (fleet stop)', tone: 'danger' }
  // A person at the robot is in charge of it (ICD Draft 3): the FMS gives it no work until they hand it back.
  if (r.operating_mode === 'TEACHIN') return { label: 'Scanning a floor', tone: 'accent' }
  if (r.operating_mode && r.operating_mode !== 'AUTOMATIC') return { label: `${r.operating_mode[0]}${r.operating_mode.slice(1).toLowerCase().replaceAll('_', '-')} mode`, tone: 'warning' }
  if (r.paused) return { label: r.pause_button ? 'Paused at the robot' : 'Paused', tone: 'warning' }
  if (r.charging) return { label: 'Charging', tone: 'accent' }
  if (r.driving) return { label: 'Driving', tone: 'success' }
  return { label: 'Idle', tone: 'muted' }
}

export const TONE_CLS = { muted: 'text-muted', danger: 'text-danger', warning: 'text-warning', accent: 'text-accent',
  success: 'text-success' }
