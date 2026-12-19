/**
 * DSH-side bridge for the AstrBot control indicator.
 *
 * DSH's own cua-animations package draws per-window borders but is not mounted
 * in the standalone cua-mcp profile and has no "Astrbot..." notice. This
 * plugin follows the cua-mcp session events and drives a small Python sidecar
 * that reuses Windows-MCP's click-through control overlay.
 */
import { spawn } from 'node:child_process'

export const name = 'astrbot-control-indicator'

const LINGER_MS = 1200
const STOP_GRACE_MS = 1500

export function apply(ctx, config) {
  const python = config?.python
  const script = config?.script
  if (typeof python !== 'string' || !python || typeof script !== 'string' || !script) return

  let child = null
  let stopping = false
  let active = 0
  let screenshots = 0
  let hideTimer = null

  const report = (message) => {
    try { ctx.logger.warn(`[astrbot-control-indicator] ${message}`) } catch {}
  }
  const cancelHide = () => {
    if (hideTimer !== null) {
      clearTimeout(hideTimer)
      hideTimer = null
    }
  }
  const ensureChild = () => {
    if (child) return child
    let proc
    try {
      proc = spawn(python, ['-X', 'utf8', script], {
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
      })
    } catch (error) {
      report(`cannot start overlay helper: ${String(error)}`)
      return null
    }
    child = proc
    let diagnostics = ''
    proc.stdout.setEncoding('utf8')
    proc.stdout.on('data', () => {})
    proc.stderr.setEncoding('utf8')
    proc.stderr.on('data', (chunk) => {
      diagnostics = (diagnostics + chunk).slice(-2000)
    })
    proc.on('error', (error) => {
      if (child === proc) child = null
      report(`overlay helper error: ${String(error)}`)
    })
    proc.on('exit', (code, signal) => {
      if (child === proc) child = null
      if (!stopping) report(`overlay helper exited (${code}, ${signal}): ${diagnostics.trim()}`)
    })
    proc.stdin.on('error', () => {})
    return proc
  }
  const send = (command) => {
    if (stopping) return
    const proc = ensureChild()
    if (!proc || !proc.stdin || proc.stdin.destroyed) return
    try {
      proc.stdin.write(`${command}\n`)
    } catch (error) {
      report(`cannot send ${command} to overlay helper: ${String(error)}`)
    }
  }
  const clearState = () => {
    cancelHide()
    active = 0
    screenshots = 0
    send('hide')
  }

  ctx.on('session/event', (_session, event) => {
    if (!event || typeof event !== 'object') return
    if (event.type === 'turn/end') {
      clearState()
      return
    }
    const data = event.data
    if (!data || data.name !== 'cua') return
    const method = data.arguments?.method
    if (typeof method !== 'string') return

    if (event.type === 'tool/ptc-dispatch-start') {
      cancelHide()
      if (method === 'screenshot') {
        screenshots += 1
        // Hide before the capture so the indicator is not in the screenshot.
        send('hide')
        return
      }
      active += 1
      send('show')
    } else if (event.type === 'tool/ptc-dispatch') {
      if (method === 'screenshot') {
        screenshots = Math.max(0, screenshots - 1)
        if (screenshots === 0 && active > 0) send('show')
        return
      }
      active = Math.max(0, active - 1)
      if (active === 0 && screenshots === 0) {
        cancelHide()
        hideTimer = setTimeout(() => {
          hideTimer = null
          send('hide')
        }, LINGER_MS)
      }
    }
  })

  // cua/operation-submit is the earlier of the two notices for a screenshot.
  ctx.on('cua/operation-submit', (event) => {
    if (event?.method === 'screenshot') send('hide')
  })
  ctx.on('agent/disposed', clearState)

  ctx.effect(() => () => {
    stopping = true
    cancelHide()
    const proc = child
    child = null
    if (!proc) return
    try {
      proc.stdin.write('quit\n')
      proc.stdin.end()
    } catch {}
    const timer = setTimeout(() => {
      try { proc.kill() } catch {}
    }, STOP_GRACE_MS)
    timer.unref?.()
  }, 'astrbot-control-indicator')

  // Pre-start the sidecar so the first operation does not pay its import cost.
  ensureChild()
}
