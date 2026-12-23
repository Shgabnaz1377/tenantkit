import { beforeEach, describe, expect, it, vi } from 'vitest'

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

const SESSION = {
  access: 'acc-acme',
  refresh: 'ref-1',
  tenant: { slug: 'acme', name: 'Acme', role: 'owner', onboarded: true },
  tenants: [
    { slug: 'acme', name: 'Acme', role: 'owner', onboarded: true },
    { slug: 'globex', name: 'Globex', role: 'member', onboarded: true },
  ],
}
const THEME = { tenant: 'acme', tenant_name: 'Acme', primary_color: '#112233' }

// session.js keeps module state, so every test gets a fresh copy.
async function freshSession(routes) {
  vi.resetModules()
  localStorage.clear()
  const fetchMock = vi.fn(async (url, init) => {
    const key = `${init.method} ${url}`
    const handler = routes[key]
    if (!handler) throw new Error(`Unexpected request: ${key}`)
    return typeof handler === 'function' ? handler(JSON.parse(init.body ?? 'null'), init) : handler
  })
  vi.stubGlobal('fetch', fetchMock)
  const mod = await import('../src/auth/session.js')
  return { ...mod, fetchMock }
}

beforeEach(() => {
  vi.unstubAllGlobals()
})

describe('signup', () => {
  it('sends snake_case fields and signs the user in', async () => {
    const s = await freshSession({
      'POST /api/auth/signup/': jsonResponse(201, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.signup({
      username: 'erin',
      email: 'e@example.com',
      password: 'pw',
      tenantSlug: 'acme',
      tenantName: 'Acme',
    })
    const [, init] = s.fetchMock.mock.calls[0]
    expect(JSON.parse(init.body)).toEqual({
      username: 'erin',
      email: 'e@example.com',
      password: 'pw',
      tenant_slug: 'acme',
      tenant_name: 'Acme',
    })
    expect(init.headers.Authorization).toBeUndefined()
    expect(s.isAuthenticated()).toBe(true)
    expect(s.session.tenant).toBe('acme')
    expect(s.session.themeTenantName).toBe('Acme')
  })
})

describe('start-up on the main site', () => {
  it('asks which tenant the host is, and skips the theme when there is none', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: null, name: null }),
    })
    expect(await s.detectHostTenant()).toBeNull()
    await s.loadTheme()
    expect(s.fetchMock.mock.calls.map(([url]) => url)).toEqual(['/api/tenant/current/'])
    expect(s.session.themeTenantName).toBeNull()
  })
})

describe('signup on a tenant subdomain', () => {
  it('is refused before anything is sent', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: 'acme', name: 'Acme' }),
    })
    await s.detectHostTenant()
    expect(s.session.hostTenant).toBe('acme')
    await expect(
      s.signup({ username: 'x', email: 'x@x.io', password: 'p', tenantSlug: 'n', tenantName: 'N' }),
    ).rejects.toThrow(/main site/)
    expect(s.fetchMock.mock.calls.map(([url]) => url)).not.toContain('/api/auth/signup/')
  })
})

describe('logout', () => {
  async function signedIn(extraRoutes = {}) {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      ...extraRoutes,
    })
    await s.login('alice', 'pw')
    return s
  }

  it('revokes the refresh token on the server and clears the session', async () => {
    const s = await signedIn({ 'POST /api/auth/logout/': jsonResponse(204, null) })
    await s.logout()
    const [url, init] = s.fetchMock.mock.calls.at(-1)
    expect(url).toBe('/api/auth/logout/')
    expect(JSON.parse(init.body)).toEqual({ refresh: 'ref-1', everywhere: false })
    expect(s.isAuthenticated()).toBe(false)
    expect(localStorage.getItem('tenantkit.session')).toBeNull()
  })

  it('can sign out everywhere', async () => {
    const s = await signedIn({ 'POST /api/auth/logout/': jsonResponse(204, null) })
    await s.logout({ everywhere: true })
    expect(JSON.parse(s.fetchMock.mock.calls.at(-1)[1].body).everywhere).toBe(true)
  })

  it('still ends the local session when the server is unreachable', async () => {
    const s = await signedIn({
      'POST /api/auth/logout/': () => {
        throw new TypeError('Failed to fetch')
      },
    })
    await expect(s.logout()).resolves.toBeUndefined()
    expect(s.isAuthenticated()).toBe(false)
  })

  it('does not call the server when a dead refresh token forces a sign-out', async () => {
    const s = await signedIn({
      'POST /api/auth/refresh/': jsonResponse(401, { detail: 'Token is blacklisted' }),
    })
    expect(await s.refreshAccess()).toBe(false)
    expect(s.isAuthenticated()).toBe(false)
    expect(s.fetchMock.mock.calls.map(([url]) => url)).not.toContain('/api/auth/logout/')
  })
})

describe('afterLeavingTenant', () => {
  it('moves to another tenant without naming one', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body, init) => {
        expect(body).toEqual({ refresh: 'ref-1' })
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, {
          access: 'acc-globex',
          tenant: SESSION.tenants[1],
          tenants: [SESSION.tenants[1]],
        })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe('globex')
    expect(s.session.tenants.map((t) => t.slug)).toEqual(['globex'])
  })

  it('ends the session when no tenant is left', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(403, {
        detail: 'You do not belong to any tenant yet.',
      }),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBeNull()
    expect(s.isAuthenticated()).toBe(false)
  })
})
