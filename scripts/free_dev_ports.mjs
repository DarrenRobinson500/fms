// Frees the development ports before `pnpm dev` starts. On Windows a stopped or failed `pnpm dev` can
// leave its Vite servers running, and the next start then fails with "Port 5277 is already in use".
//
//     node scripts/free_dev_ports.mjs 5277 5278 8100
//
// Only this project's own servers are closed. If anything else holds a port, nothing is closed and
// the start stops with the program's name. Windows only: elsewhere it does nothing.
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const ports = process.argv.slice(2).map(Number)

if (!ports.length || ports.some((port) => !Number.isInteger(port) || port < 1 || port > 65535)) {
  console.error('Usage: node scripts/free_dev_ports.mjs <port> [<port> ...]')
  process.exit(1)
}
if (process.platform !== 'win32') process.exit(0)

// The programs listening on the ports: [{ port, pid, name, command }], one per port and program.
function holders() {
  const script = `
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    $found = @(Get-NetTCPConnection -State Listen | Where-Object { $_.LocalPort -in ${ports.join(',')} } |
      Sort-Object LocalPort, OwningProcess -Unique | ForEach-Object {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$($_.OwningProcess)"
        if ($p) { @{ port = $_.LocalPort; pid = $_.OwningProcess; name = $p.Name; command = "$($p.CommandLine)" } }
      })
    ConvertTo-Json -Compress -InputObject $found`
  const output = execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], {
    encoding: 'utf8',
  })
  return JSON.parse(output)
}

// Vite's command line holds its full path; runserver's does not, so it is known by its port.
function isOurs({ port, command }) {
  const text = command.toLowerCase().replaceAll('/', '\\')
  const vite = text.includes(`${root.toLowerCase()}\\`) && text.includes('\\vite\\bin\\vite.js')
  return vite || new RegExp(`manage\\.py"?\\s+runserver\\s+${port}\\b`).test(text)
}

const held = holders()
const others = held.filter((holder) => !isOurs(holder))
if (others.length) {
  for (const { port, pid, name } of others) {
    console.error(`Port ${port} is in use by ${name} (PID ${pid}), which is not part of this project.`)
  }
  console.error('Nothing was closed. Close it yourself, then start again.')
  process.exit(1)
}

for (const pid of new Set(held.map((holder) => holder.pid))) {
  const used = held.filter((holder) => holder.pid === pid).map((holder) => holder.port)
  console.log(`Closing a leftover dev server on port ${used.join(', ')} (PID ${pid}).`)
  try {
    execFileSync('taskkill', ['/PID', String(pid), '/T', '/F'], { stdio: 'pipe' })
  } catch {
    // It may have closed by itself, with another one: the check below decides.
  }
}

if (held.length) {
  const deadline = Date.now() + 10_000
  let left = holders()
  while (left.length && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 300))
    left = holders()
  }
  if (left.length) {
    for (const { port, pid, name } of left) console.error(`Port ${port} is still in use by ${name} (PID ${pid}).`)
    process.exit(1)
  }
}
