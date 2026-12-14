import { randomBytes } from 'node:crypto'
import { writeFileSync } from 'node:fs'

const secret = () => randomBytes(32).toString('hex')
const settings = {
  DIVINE_AUTH_SECRET: secret(),
  DIVINE_ENCRYPTION_KEY: randomBytes(32).toString('base64').replaceAll('+', '-').replaceAll('/', '_'),
  DIVINE_SUPERADMIN_EMAIL: 'admin@example.com',
  DIVINE_SUPERADMIN_PASSWORD: secret().slice(0, 32),
  POSTGRES_PASSWORD: secret(),
  DIVINE_S3_ACCESS_KEY: secret().slice(0, 20),
  DIVINE_S3_SECRET_KEY: secret().slice(0, 40),
  DIVINE_S3_BUCKET: 'divine-artifacts',
  DIVINE_API_URL: 'http://localhost:4000',
  DIVINE_WEB_URL: 'http://localhost:3000',
  DIVINE_BIND_HOST: '127.0.0.1',
}
try {
  writeFileSync(new URL('../.env', import.meta.url),
    Object.entries(settings).map(([key, value]) => key + '=' + value).join('\n') + '\n',
    { flag: 'wx', mode: 0o600 })
  console.log('Created .env. Keep this file private and back it up before deployment.')
} catch (error) {
  if (error.code !== 'EEXIST') throw error
  console.error('Existing .env left unchanged. Check its settings before starting.')
  process.exitCode = 1
}
