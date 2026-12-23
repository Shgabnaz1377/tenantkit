// Fresh demo data before every run, so the tests can rely on it.
import { execFileSync } from 'node:child_process'
import { rmSync } from 'node:fs'
import { backendDir, backendEnv, mailDir, python } from './env.js'

export default function globalSetup() {
  rmSync(mailDir, { recursive: true, force: true })
  const env = { ...process.env, ...backendEnv }
  for (const args of [['migrate', '-v0'], ['flush', '--no-input'], ['seed_demo']]) {
    execFileSync(python, ['manage.py', ...args], { cwd: backendDir, env, stdio: 'inherit' })
  }
}
