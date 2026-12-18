import { useEffect, useState } from 'react'
import { buttonCls, inputCls } from '../../../shared/AppShell'
import { addRobots, setFloor } from '../scenarioText'

// Choosing a scenario's floor and adding its robots from lists, for those who would rather not type YAML: each
// change is made to the text (onChange), which is saved and checked like any edit. floors: 'Site / Floor' (and
// library keys) as the server offers them; models: the published robot models' keys; nodes: the floor's nodes,
// where robots may start; robots: [{ serial, node }] already in the scenario.
export default function ScenarioPickers({ text, onChange, floor, floors = [], models = [], nodes = [], robots = [] }) {
  const [model, setModel] = useState('')
  const [count, setCount] = useState(1)
  const [chosen, setChosen] = useState([])
  const taken = new Set(robots.map(r => r.node))
  useEffect(() => { setChosen(c => c.filter(n => nodes.includes(n))) }, [nodes.join('\n')]) // eslint-disable-line react-hooks/exhaustive-deps
  // The start nodes: those ticked, then the first free ones, as many as there are robots.
  const free = nodes.filter(n => !taken.has(n) && !chosen.includes(n))
  const starts = [...chosen, ...free].slice(0, count)
  const toggle = (n) => setChosen(c => (c.includes(n) ? c.filter(x => x !== n) : [...c, n]))
  const add = (e) => {
    e.preventDefault()
    onChange(addRobots(text, { model, count, nodes: starts, serials: robots.map(r => r.serial) }))
    setChosen([])
  }
  const options = floor && !floors.includes(floor) ? [floor, ...floors] : floors
  return (
    <section aria-label="Choose from lists" className="border border-border rounded p-2 space-y-2 text-sm">
      <label className="flex flex-wrap items-center gap-2">
        <span className="text-muted w-16">Floor</span>
        <select aria-label="Floor" className={`${inputCls} flex-1 min-w-48`} value={floor || ''}
          onChange={e => e.target.value && onChange(setFloor(text, e.target.value))}>
          {!floor && <option value="">Choose a floor of the Sites page…</option>}
          {options.map(f => <option key={f} value={f}>{f}</option>)}
        </select>
      </label>
      <form aria-label="Add robots" onSubmit={add} className="flex flex-wrap items-center gap-2">
        <span className="text-muted w-16">Robots</span>
        <select aria-label="Robot model" className={inputCls} value={model} required onChange={e => setModel(e.target.value)}>
          <option value="">Robot model…</option>
          {models.map(m => <option key={m} value={m}>{m}</option>)}
        </select>
        <label className="flex items-center gap-1 text-muted">How many
          <input aria-label="How many" type="number" min="1" max="100" className={`${inputCls} w-16`} value={count}
            onChange={e => setCount(Math.max(1, Number(e.target.value) || 1))} />
        </label>
        <button type="submit" className={buttonCls} disabled={!model || starts.length < count}
          title={starts.length < count ? `The floor has ${nodes.length - taken.size} free nodes` : undefined}>
          Add {count === 1 ? 'robot' : `${count} robots`}
        </button>
        {nodes.length > 0 && (
          <div role="group" aria-label="Start at" className="basis-full flex flex-wrap items-center gap-1 pl-[4.5rem]">
            <span className="text-xs text-muted mr-1">Start at</span>
            {nodes.map(n => {
              const on = starts.includes(n)
              return (
                <button key={n} type="button" aria-pressed={on} onClick={() => toggle(n)}
                  title={taken.has(n) ? 'A robot starts here already' : undefined}
                  className={`px-1.5 py-0.5 rounded border text-xs ${on ? 'border-primary bg-primary text-white'
                    : taken.has(n) ? 'border-border text-subtle line-through' : 'border-border text-muted hover:text-primary'}`}>
                  {n}
                </button>
              )
            })}
          </div>
        )}
      </form>
    </section>
  )
}
