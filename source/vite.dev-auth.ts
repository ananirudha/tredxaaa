import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import type { Plugin } from 'vite'

type DevAccount = {
  name: string
  email: string
  role: 'DEVELOPER'
  status: 'VERIFIED'
  passwordHash: string
  salt: string
}

const accountPath = path.resolve(process.cwd(), '.dev/tradexa-developer.json')
const secretPath = path.resolve(process.cwd(), '.dev/tradexa-session.secret')

function readJson<T>(file: string): T | undefined {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')) as T } catch { return undefined }
}

function readSecret(): string {
  fs.mkdirSync(path.dirname(secretPath), { recursive: true, mode: 0o700 })
  try { return fs.readFileSync(secretPath, 'utf8').trim() } catch {
    const secret = crypto.randomBytes(48).toString('hex')
    fs.writeFileSync(secretPath, secret, { mode: 0o600 })
    return secret
  }
}

function verifyPassword(password: string, account: DevAccount): boolean {
  const actual = crypto.scryptSync(password, account.salt, 64)
  const expected = Buffer.from(account.passwordHash, 'hex')
  return actual.length === expected.length && crypto.timingSafeEqual(actual, expected)
}

function sign(payload: string, secret: string): string {
  return crypto.createHmac('sha256', secret).update(payload).digest('base64url')
}

function sessionCookie(req: { headers: Record<string, string | string[] | undefined> }): string | undefined {
  const cookie = req.headers.cookie
  if (Array.isArray(cookie)) return
  return cookie?.split(';').map(v => v.trim()).find(v => v.startsWith('tradexa_dev_session='))?.slice('tradexa_dev_session='.length)
}

function readSession(req: { headers: Record<string, string | string[] | undefined> }, secret: string): Record<string, unknown> | undefined {
  const cookie = sessionCookie(req)
  if (!cookie) return
  const dot = cookie.lastIndexOf('.')
  if (dot < 1) return
  const payload = cookie.slice(0, dot)
  const signature = cookie.slice(dot + 1)
  if (sign(payload, secret) !== signature) return
  try {
    const session = JSON.parse(Buffer.from(payload, 'base64url').toString('utf8')) as Record<string, unknown>
    if (typeof session.exp !== 'number' || session.exp < Date.now()) return
    if (session.role !== 'DEVELOPER') return
    return session
  } catch { return }
}

export function tradexaDevAuthPlugin(): Plugin {
  return {
    name: 'tradexa-development-auth',
    apply: 'serve',
    configureServer(server) {
      if (process.env.NODE_ENV === 'production') return
      const secret = readSecret()
      server.middlewares.use('/__tradexa_dev', (req, res, next) => {
        const account = readJson<DevAccount>(accountPath)
        if (!account || account.role !== 'DEVELOPER' || account.status !== 'VERIFIED') {
          res.statusCode = 503
          res.setHeader('Content-Type', 'application/json')
          res.end(JSON.stringify({ error: 'Development account is not configured.' }))
          return
        }
        const url = req.url || ''
        res.setHeader('Content-Type', 'application/json')
        if (url === '/session' && req.method === 'GET') {
          const session = readSession(req, secret)
          if (!session) { res.statusCode = 401; res.end(JSON.stringify({ authenticated: false })); return }
          res.end(JSON.stringify({ authenticated: true, name: account.name, email: account.email, role: account.role, status: account.status }))
          return
        }
        if (url === '/logout' && req.method === 'POST') {
          res.setHeader('Set-Cookie', 'tradexa_dev_session=; HttpOnly; Path=/; SameSite=Strict; Max-Age=0')
          res.end(JSON.stringify({ ok: true }))
          return
        }
        if (url === '/login' && req.method === 'POST') {
          let body = ''
          req.setEncoding('utf8')
          req.on('data', chunk => { body += chunk })
          req.on('end', () => {
            try {
              const { email, password } = JSON.parse(body) as { email?: string; password?: string }
              if (!email || email.toLowerCase() !== account.email.toLowerCase() || !password || !verifyPassword(password, account)) {
                res.statusCode = 401
                res.end(JSON.stringify({ error: 'Invalid developer credentials.' }))
                return
              }
              const payload = Buffer.from(JSON.stringify({ role: 'DEVELOPER', exp: Date.now() + 12 * 60 * 60 * 1000 })).toString('base64url')
              const cookie = `${payload}.${sign(payload, secret)}`
              res.setHeader('Set-Cookie', `tradexa_dev_session=${cookie}; HttpOnly; Path=/; SameSite=Strict; Max-Age=${12 * 60 * 60}`)
              res.end(JSON.stringify({ authenticated: true, name: account.name, email: account.email, role: account.role, status: account.status }))
            } catch {
              res.statusCode = 400
              res.end(JSON.stringify({ error: 'Invalid request.' }))
            }
          })
          return
        }
        next()
      })
    },
  }
}
