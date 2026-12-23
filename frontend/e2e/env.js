// Settings shared by the backend server and the database reset.
//
// The tests wipe and re-seed their database, so they never use the one in
// DATABASE_URL: E2E_DATABASE_URL picks it, and the default is a throwaway
// SQLite file next to the backend.
import { fileURLToPath } from 'node:url'

export const backendDir = fileURLToPath(new URL('../../backend', import.meta.url))
export const python = process.env.E2E_PYTHON ?? 'python'

export const backendEnv = {
  DJANGO_DEBUG: '1',
  DATABASE_URL: process.env.E2E_DATABASE_URL ?? `sqlite:///${backendDir}/e2e.sqlite3`,
}
