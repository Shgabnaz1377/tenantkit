// Settings shared by the backend server and the database reset.
//
// The tests wipe and re-seed their database, so they never use the one in
// DATABASE_URL: E2E_DATABASE_URL picks it, and the default is a throwaway
// SQLite file next to the backend.
import { fileURLToPath } from 'node:url'

export const backendDir = fileURLToPath(new URL('../../backend', import.meta.url))
export const python = process.env.E2E_PYTHON ?? 'python'

// Mail is written to files here, so tests can follow the links in it.
export const mailDir = `${backendDir}/e2e-mail`

export const backendEnv = {
  DJANGO_DEBUG: '1',
  // No worker in the tests: Celery tasks (mail, onboarding) run in the request.
  CELERY_TASK_ALWAYS_EAGER: '1',
  EMAIL_BACKEND: 'django.core.mail.backends.filebased.EmailBackend',
  EMAIL_FILE_PATH: mailDir,
  DATABASE_URL: process.env.E2E_DATABASE_URL ?? `sqlite:///${backendDir}/e2e.sqlite3`,
}
