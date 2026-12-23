/**
 * Host 侧的 Client 桥：侧栏 UI 通过同源 /dsh-window-fusion/* 路由读写窗口状态。
 * DSH Host 与 Python 伴生进程之间仍只走 127.0.0.1 上的换行 JSON 控制口。
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs'
import { connect } from 'node:net'
import os from 'node:os'
import path from 'node:path'

const PREFIX = '/dsh-window-fusion'

function stateDir() {
  const base = process.env.LOCALAPPDATA || process.env.HOME || os.homedir()
  return path.join(base, 'AIWindowFusion')
}

function controlFile() {
  return path.join(stateDir(), 'dsh_host.json')
}

function settingsFile() {
  return path.join(stateDir(), 'settings.json')
}

function readSettings() {
  try {
    const value = JSON.parse(readFileSync(settingsFile(), 'utf8'))
    return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
  } catch {
    return {}
  }
}

/** UI 里保存的 hotkey；空字符串是合法的「已关闭」。没保存过返回 undefined。 */
export function savedHotkey() {
  const value = readSettings().hotkey
  return typeof value === 'string' ? value : undefined
}

function writeSettings(patch) {
  try {
    mkdirSync(stateDir(), { recursive: true })
    const next = { ...readSettings(), ...patch }
    const file = settingsFile()
    const temp = file + '.tmp'
    writeFileSync(temp, JSON.stringify(next, null, 2), 'utf8')
    renameSync(temp, file)
    return true
  } catch {
    return false
  }
}

/** 给伴生进程发一条控制请求，返回解析后的一行 JSON。 */
export function control(request, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    let info
    try {
      info = JSON.parse(readFileSync(controlFile(), 'utf8'))
    } catch {
      reject(Object.assign(new Error('window-fusion sidecar is not running'), { code: 'SIDECAR_NOT_RUNNING' }))
      return
    }
    const port = Number(info && info.port)
    if (!Number.isInteger(port) || port <= 0) {
      reject(Object.assign(new Error('window-fusion sidecar is not running'), { code: 'SIDECAR_NOT_RUNNING' }))
      return
    }

    let settled = false
    let buffer = ''
    let timer = null
    const socket = connect({ host: '127.0.0.1', port })
    const finish = (error, value) => {
      if (settled) return
      settled = true
      if (timer !== null) clearTimeout(timer)
      socket.destroy()
      if (error) reject(error)
      else resolve(value)
    }
    timer = setTimeout(() => finish(Object.assign(new Error('window-fusion control timed out'), { code: 'SIDECAR_TIMEOUT' })), timeoutMs)
    socket.setEncoding('utf8')
    socket.on('connect', () => { socket.write(JSON.stringify(request) + '\n') })
    socket.on('data', (chunk) => {
      buffer += chunk
      const at = buffer.indexOf('\n')
      if (at === -1) return
      try {
        finish(null, JSON.parse(buffer.slice(0, at)))
      } catch (err) {
        finish(err)
      }
    })
    socket.on('error', (error) => finish(error))
    socket.on('close', () => {
      if (!settled) finish(Object.assign(new Error('window-fusion control closed'), { code: 'SIDECAR_CLOSED' }))
    })
  })
}

function sendJson(response, status, payload) {
  const body = JSON.stringify(payload)
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(body),
  })
  response.end(body)
}

function loopbackHost(host) {
  if (!host) return false
  const lower = host.toLowerCase()
  if (lower.startsWith('[')) return lower.startsWith('[::1]')
  const name = lower.split(':')[0]
  return name === '127.0.0.1' || name === 'localhost'
}

/** 只让本机同源页面调用；Desktop 的协议代理可能拿掉 Origin，此时放行。 */
function requestAllowed(request) {
  const host = request.headers.host
  if (host !== undefined && !loopbackHost(host)) return false
  if (request.headers['sec-fetch-site'] === 'cross-site') return false
  const origin = request.headers.origin
  if (origin === undefined) return true
  try {
    const url = new URL(origin)
    if (url.protocol === 'dsh-app:') return true
    if (host === undefined) return loopbackHost(url.host)
    if (url.host === host.toLowerCase()) return true
    // Chromium 可能把 loopback 同源 Origin 的显式端口省略（127.0.0.1:3080 → 127.0.0.1）。
    if (url.port === '' && loopbackHost(host)) {
      const lower = host.toLowerCase()
      const hostname = lower.startsWith('[') ? lower.slice(0, lower.indexOf(']') + 1) : lower.split(':')[0]
      return url.hostname.toLowerCase() === hostname
    }
    return false
  } catch {
    return false
  }
}

function jsonRequest(request) {
  const value = request.headers['content-type']
  return typeof value === 'string' && value.split(';', 1)[0].trim().toLowerCase() === 'application/json'
}

async function readJsonBody(request, maxBytes = 16384) {
  const chunks = []
  let total = 0
  for await (const chunk of request) {
    total += chunk.length
    if (total > maxBytes) throw new Error('body too large')
    chunks.push(chunk)
  }
  if (chunks.length === 0) return {}
  const value = JSON.parse(Buffer.concat(chunks).toString('utf8'))
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error('invalid json body')
  return value
}

/**
 * 向 webServer 注册七条本机路由。返回值的生命周期挂在 ctx 上：
 * 插件卸载或 Host 重载时由 ctx.effect 自动注销。
 */
export function registerBridge(ctx, log = () => {}) {
  ctx.inject(['webServer'], (webCtx) => {
    const server = webCtx.webServer
    if (!server || typeof server.register !== 'function') {
      log('window-fusion: webServer 不可用，侧栏 UI 无法读取状态')
      return
    }

    const mount = (suffix, handler) => {
      try {
        webCtx.effect(() => server.register({
          kind: 'exact',
          path: PREFIX + suffix,
          handler: async (request, response) => {
            if (!requestAllowed(request)) {
              sendJson(response, 403, { ok: false, error: 'forbidden' })
              return
            }
            if (request.method === 'POST' && !jsonRequest(request)) {
              sendJson(response, 415, { ok: false, error: 'json_required' })
              return
            }
            try {
              await handler(request, response)
            } catch (error) {
              log(`window-fusion: route ${suffix} failed: ${error && error.stack ? error.stack : error}`)
              if (!response.headersSent) sendJson(response, 500, { ok: false, error: 'internal_error' })
            }
          },
        }), `window-fusion: ${suffix}`)
      } catch (error) {
        log(`window-fusion: 无法注册 ${suffix}: ${error && error.message ? error.message : error}`)
      }
    }

    mount('/state', async (request, response) => {
      if (request.method !== 'GET') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      try {
        const out = await control({ cmd: 'list' })
        if (!out || out.ok !== true) return sendJson(response, 502, { ok: false, error: 'sidecar_error' })
        sendJson(response, 200, {
          ok: true,
          active: Number(out.active) || 0,
          tabs: Array.isArray(out.tabs) ? out.tabs : [],
          hwnds: Array.isArray(out.hwnds) ? out.hwnds : [],
          hotkey: typeof out.hotkey === 'string' ? out.hotkey : null,
          layout: out.layout === 'floating' ? 'floating' : 'sidebar',
          settingsAt: Number(out.settingsAt) || 0,
        })
      } catch (error) {
        // The Client polls this route while the window is open; an intentionally stopped
        // sidecar should not append one line per second to plugin.log.
        if (!error || error.code !== 'SIDECAR_NOT_RUNNING') {
          log(`window-fusion: state unavailable: ${error && error.message ? error.message : error}`)
        }
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/hotkey', async (request, response) => {
      if (request.method !== 'POST') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      let body
      try { body = await readJsonBody(request) } catch { return sendJson(response, 400, { ok: false, error: 'bad_body' }) }
      if (typeof body.hotkey !== 'string') return sendJson(response, 400, { ok: false, error: 'bad_hotkey' })
      const spec = body.hotkey.trim()
      if (spec.length > 64 || /[\r\n]/.test(spec)) return sendJson(response, 400, { ok: false, error: 'hotkey_rejected' })
      try {
        await control({ cmd: 'hotkey', spec })
        const expected = spec || null
        let current = null
        for (let i = 0; i < 25; i++) {
          await new Promise(resolve => setTimeout(resolve, 40))
          const out = await control({ cmd: 'list' })
          current = typeof out.hotkey === 'string' ? out.hotkey : null
          if (current === expected) break
        }
        if (current !== expected) {
          return sendJson(response, 409, { ok: false, error: 'hotkey_rejected', hotkey: current })
        }
        if (!writeSettings({ hotkey: spec })) return sendJson(response, 500, { ok: false, error: 'settings_write_failed' })
        sendJson(response, 200, { ok: true, hotkey: current })
      } catch {
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/candidates', async (request, response) => {
      if (request.method !== 'GET') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      try {
        const out = await control({ cmd: 'candidates' }, 4000)
        sendJson(response, out && out.ok === true ? 200 : 502, out || { ok: false, error: 'sidecar_error' })
      } catch (error) {
        log(`window-fusion: candidates unavailable: ${error && error.message ? error.message : error}`)
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/activate', async (request, response) => {
      if (request.method !== 'POST') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      let body
      try { body = await readJsonBody(request) } catch { return sendJson(response, 400, { ok: false, error: 'bad_body' }) }
      const index = Number(body.index)
      if (!Number.isInteger(index) || index < 0) return sendJson(response, 400, { ok: false, error: 'bad_index' })
      try {
        const out = await control({ cmd: 'activate', index })
        sendJson(response, out && out.ok === true ? 200 : 409, out || { ok: false, error: 'sidecar_error' })
      } catch {
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/close', async (request, response) => {
      if (request.method !== 'POST') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      let body
      try { body = await readJsonBody(request) } catch { return sendJson(response, 400, { ok: false, error: 'bad_body' }) }
      const index = Number(body.index)
      if (!Number.isInteger(index) || index <= 0) return sendJson(response, 400, { ok: false, error: 'bad_index' })
      try {
        const out = await control({ cmd: 'close', index })
        sendJson(response, out && out.ok === true ? 200 : 409, out || { ok: false, error: 'sidecar_error' })
      } catch {
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/add', async (request, response) => {
      if (request.method !== 'POST') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      let body
      try { body = await readJsonBody(request) } catch { return sendJson(response, 400, { ok: false, error: 'bad_body' }) }
      const hwnd = Number(body.hwnd)
      if (!Number.isInteger(hwnd) || hwnd <= 0) return sendJson(response, 400, { ok: false, error: 'bad_hwnd' })
      try {
        const out = await control({ cmd: 'add', hwnd: String(hwnd) })
        sendJson(response, out && out.ok === true ? 200 : 409, out || { ok: false, error: 'sidecar_error' })
      } catch {
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    mount('/launch', async (request, response) => {
      if (request.method !== 'POST') return sendJson(response, 405, { ok: false, error: 'method_not_allowed' })
      let body
      try { body = await readJsonBody(request) } catch { return sendJson(response, 400, { ok: false, error: 'bad_body' }) }
      const name = typeof body.name === 'string' ? body.name : ''
      const file = typeof body.path === 'string' ? body.path : ''
      if (!name && !file) return sendJson(response, 400, { ok: false, error: 'bad_candidate' })
      try {
        const out = await control({ cmd: 'launch', name, path: file })
        sendJson(response, out && out.ok === true ? 200 : 409, out || { ok: false, error: 'sidecar_error' })
      } catch {
        sendJson(response, 503, { ok: false, error: 'sidecar_unavailable' })
      }
    })

    log('window-fusion: bridge ready')
  })
}
