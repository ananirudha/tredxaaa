import crypto from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

const password = process.env.TRADexa_DEV_PASSWORD
if (!password) {
  console.error('Set TRADexa_DEV_PASSWORD before running this seed script.')
  process.exit(1)
}

const dir = path.resolve('.dev')
fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
const salt = crypto.randomBytes(16).toString('hex')
const passwordHash = crypto.scryptSync(password, salt, 64).toString('hex')
const account = {
  name: 'Tradexa Developer',
  email: 'developer@tradexa.local',
  role: 'DEVELOPER',
  status: 'VERIFIED',
  passwordHash,
  salt,
}
fs.writeFileSync(path.join(dir, 'tradexa-developer.json'), JSON.stringify(account, null, 2), { mode: 0o600 })
console.log('Development account seeded in .dev/tradexa-developer.json')
