import { beforeEach, describe, expect, it, vi } from 'vitest'

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body }
}

const ALICE = { id: 1, username: 'alice' }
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

describe('signup from an invite link', () => {
  it('sends the token instead of a tenant and starts tenantless', async () => {
    const s = await freshSession({
      'POST /api/auth/signup/': jsonResponse(201, { ...SESSION, tenant: null, tenants: [] }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.signup({ username: 'erin', email: 'e@example.com', password: 'pw', inviteToken: 't' })
    const [, init] = s.fetchMock.mock.calls[0]
    expect(JSON.parse(init.body)).toEqual({
      username: 'erin',
      email: 'e@example.com',
      password: 'pw',
      invite_token: 't',
    })
    expect(s.isAuthenticated()).toBe(true)
    expect(s.session.tenant).toBeNull()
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

  it('stays signed in without a tenant when none is left', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(200, {
        access: 'acc-none',
        tenant: null,
        tenants: [],
      }),
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBeNull()
    expect(s.isAuthenticated()).toBe(true)
    expect(s.hasTenant()).toBe(false)
    expect(s.session.tenants).toEqual([])
  })

  it('ends the session when it cannot be renewed', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(401, { detail: 'Token is blacklisted' }),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBeNull()
    expect(s.isAuthenticated()).toBe(false)
  })
})

describe('sessions without a tenant', () => {
  const TENANTLESS = { access: 'acc-none', refresh: 'ref-9', tenant: null, tenants: [] }
  const DAVE_IN_ACME = [{ slug: 'acme', name: 'Acme', role: 'member', onboarded: true }]

  it('signs in with no tenant, then moves straight into an accepted invitation', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, TENANTLESS),
      'GET /api/tenant/theme/': (_, init) =>
        init.headers['X-Tenant'] ? jsonResponse(200, THEME) : jsonResponse(404, {}),
      'POST /api/me/invitations/7/accept/': (_, init) => {
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, {})
      },
      'GET /api/tenants/': jsonResponse(200, DAVE_IN_ACME),
      'POST /api/auth/refresh/': (body) => {
        expect(body).toEqual({ refresh: 'ref-9', tenant: 'acme' })
        return jsonResponse(200, {
          access: 'acc-acme',
          tenant: DAVE_IN_ACME[0],
          tenants: DAVE_IN_ACME,
        })
      },
    })
    await s.login('dave', 'pw')
    expect(s.isAuthenticated()).toBe(true)
    expect(s.hasTenant()).toBe(false)
    expect(await s.acceptInvitation({ id: 7, tenant: 'acme' })).toBe(true)
    expect(s.session.tenant).toBe('acme')
    expect(s.session.theme.primary_color).toBe('#112233')
  })

  it('accepting while in a tenant keeps the current one', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/me/invitations/3/accept/': jsonResponse(200, {}),
      'GET /api/tenants/': jsonResponse(200, SESSION.tenants),
    })
    await s.login('alice', 'pw')
    expect(await s.acceptInvitation({ id: 3, tenant: 'globex' })).toBe(false)
    expect(s.session.tenant).toBe('acme')
  })
})

describe('password reset and email verification', () => {
  it('asks for a reset link without a token or tenant', async () => {
    const s = await freshSession({
      'POST /api/auth/password-reset/': (body, init) => {
        expect(body).toEqual({ user: 'alice' })
        expect(init.headers.Authorization).toBeUndefined()
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(202, null)
      },
    })
    await s.requestPasswordReset('alice')
    expect(s.fetchMock).toHaveBeenCalledTimes(1)
  })

  it('a reset ends the session in this browser too', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/password-reset/confirm/': (body) => {
        expect(body).toEqual({ uid: 'MQ', token: 't0k', password: 'new-pass-123' })
        return jsonResponse(204, null)
      },
    })
    await s.login('alice', 'pw')
    await s.resetPassword({ uid: 'MQ', token: 't0k', password: 'new-pass-123' })
    expect(s.isAuthenticated()).toBe(false)
  })

  it('a refused reset keeps the session', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/password-reset/confirm/': jsonResponse(400, { token: ['expired'] }),
    })
    await s.login('alice', 'pw')
    await expect(s.resetPassword({ uid: 'MQ', token: 'old', password: 'x' })).rejects.toThrow()
    expect(s.isAuthenticated()).toBe(true)
  })

  it('verifying while signed in refreshes the flag', async () => {
    const unverified = { ...SESSION, user: { id: 1, username: 'alice', email_verified: false } }
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, unverified),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/verify-email/': jsonResponse(204, null),
      'POST /api/auth/refresh/': jsonResponse(200, {
        access: 'acc-2',
        tenant: SESSION.tenant,
        tenants: SESSION.tenants,
        user: { id: 1, username: 'alice', email_verified: true },
      }),
    })
    await s.login('alice', 'pw')
    expect(s.session.user.email_verified).toBe(false)
    await s.verifyEmail('tok')
    expect(s.session.user.email_verified).toBe(true)
  })
})

describe('resendVerification', () => {
  it('updates the flag when there was nothing to send', async () => {
    const unverified = { ...SESSION, user: { id: 1, username: 'alice', email_verified: false } }
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, unverified),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/verify-email/resend/': jsonResponse(200, {
        sent: false,
        email_verified: true,
      }),
    })
    await s.login('alice', 'pw')
    expect(await s.resendVerification()).toBe(false)
    expect(s.session.user.email_verified).toBe(true)
  })
})

describe('changePassword', () => {
  it('keeps this browser signed in with the new tokens', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/password/': (body, init) => {
        expect(body).toEqual({ current_password: 'pw', new_password: 'new-pw-123' })
        expect(init.headers.Authorization).toBe('Bearer acc-acme')
        return jsonResponse(200, { ...SESSION, access: 'acc-new', refresh: 'ref-new' })
      },
    })
    await s.login('alice', 'pw')
    await s.changePassword('pw', 'new-pw-123')
    expect(s.session.refresh).toBe('ref-new')
    expect(s.session.access).toBe('acc-new')
  })
})

describe('appearance', () => {
  function stubSystem(dark) {
    const listeners = []
    const query = {
      matches: dark,
      addEventListener: (_, fn) => listeners.push(fn),
    }
    vi.stubGlobal('matchMedia', () => query)
    return {
      flip(value) {
        query.matches = value
        listeners.forEach((fn) => fn())
      },
    }
  }

  it('follows the system until someone picks, then remembers the pick', async () => {
    const system = stubSystem(true)
    let s = await freshSession({})
    expect(s.session.appearance).toBe('system')
    expect(s.isDarkNow()).toBe(true)
    await s.loadTheme()
    expect(document.documentElement.style.colorScheme).toBe('dark')
    system.flip(false)
    expect(document.documentElement.style.colorScheme).toBe('light')

    s.setAppearance('dark')
    expect(document.documentElement.style.colorScheme).toBe('dark')
    system.flip(false) // A chosen appearance ignores the system.
    expect(document.documentElement.style.colorScheme).toBe('dark')
    expect(localStorage.getItem('tenantkit.appearance')).toBe('dark')

    // A new page load reads it back (freshSession clears storage, so restore it).
    vi.resetModules()
    localStorage.setItem('tenantkit.appearance', 'light')
    s = await import('../src/auth/session.js')
    expect(s.session.appearance).toBe('light')
    expect(s.isDarkNow()).toBe(false)
    expect(() => s.setAppearance('purple')).toThrow('Unknown appearance')
  })

  it('survives signing out', async () => {
    stubSystem(false)
    const s = await freshSession({
      'POST /api/auth/signup/': jsonResponse(201, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    s.setAppearance('dark')
    await s.signup({
      username: 'e',
      email: 'e@x.io',
      password: 'pw',
      tenantSlug: 'a',
      tenantName: 'A',
    })
    await s.logout()
    expect(s.session.appearance).toBe('dark')
    expect(document.documentElement.style.colorScheme).toBe('dark')
  })

  it('draws a saved pick on load, before any request', async () => {
    stubSystem(false)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    vi.resetModules()
    localStorage.clear()
    localStorage.setItem('tenantkit.appearance', 'dark')
    document.documentElement.style.colorScheme = ''
    await import('../src/auth/session.js')
    expect(document.documentElement.style.colorScheme).toBe('dark')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('draws the theme as saved while the Branding editor is open', async () => {
    stubSystem(true)
    const s = await freshSession({})
    expect(document.documentElement.style.colorScheme).toBe('dark')
    s.setEditingTheme(true)
    expect(document.documentElement.style.colorScheme).toBe('light')
    s.setEditingTheme(false)
    expect(document.documentElement.style.colorScheme).toBe('dark')
  })
})

describe('sign-in links', () => {
  it('asks for a link, naming the tenant of a tenant subdomain', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: 'acme', name: 'Acme' }),
      'POST /api/auth/login/link/': (body, init) => {
        expect(body).toEqual({ user: 'alice', tenant: 'acme' })
        expect(init.headers.Authorization).toBeUndefined()
        return jsonResponse(202, null)
      },
    })
    await s.detectHostTenant()
    await s.requestSignInLink('alice')
    expect(s.fetchMock).toHaveBeenCalledTimes(2)
  })

  it('signs in with the token and draws the theme', async () => {
    const s = await freshSession({
      'POST /api/auth/login/link/confirm/': (body) => {
        expect(body).toEqual({ token: 'tok' })
        return jsonResponse(200, SESSION)
      },
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.loginWithLink('tok')
    expect(s.isAuthenticated()).toBe(true)
    expect(s.session.tenant).toBe('acme')
  })

  it('leaves the session alone while a code is still needed', async () => {
    const s = await freshSession({
      'POST /api/auth/login/link/confirm/': jsonResponse(200, {
        two_factor_required: true,
        challenge: 'ch',
      }),
    })
    expect(await s.loginWithLink('tok')).toEqual({ two_factor_required: true, challenge: 'ch' })
    expect(s.isAuthenticated()).toBe(false)
    expect(s.fetchMock).toHaveBeenCalledTimes(1)
  })
})

describe('tenants that ask for two-factor', () => {
  const BLOCKED = {
    access: 'acc-none',
    tenant: null,
    tenants: [{ slug: 'acme', name: 'Acme', role: 'member', requires_two_factor: true }],
    user: { username: 'dave', two_factor: false },
  }

  it('lists the tenants waiting for two-factor', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { refresh: 'r', ...BLOCKED }),
    })
    await s.login('dave', 'pw')
    expect(s.tenantsNeedingTwoFactor().map((t) => t.slug)).toEqual(['acme'])
  })

  it('a refusal inside the tenant moves the session out of it', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, {
        ...SESSION,
        user: { username: 'dave', two_factor: false },
      }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
      'POST /api/auth/refresh/': (body, init) => {
        expect(body).toEqual({ refresh: 'ref-1' })
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, BLOCKED)
      },
    })
    await s.login('dave', 'pw')
    expect(s.session.tenant).toBe('acme')
    await expect(s.api.get('/projects/')).rejects.toThrow('asks every member')
    expect(s.session.tenant).toBeNull()
    expect(s.isAuthenticated()).toBe(true)
  })

  it('turning it on goes into the tenant that was waiting', async () => {
    let refreshed = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { refresh: 'r', ...BLOCKED }),
      'POST /api/auth/2fa/confirm/': jsonResponse(200, {
        recovery_codes: ['a', 'b'],
        ...BLOCKED,
        user: { username: 'dave', two_factor: true },
      }),
      'POST /api/auth/refresh/': () => {
        refreshed += 1
        return jsonResponse(200, { ...SESSION, user: { username: 'dave', two_factor: true } })
      },
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.login('dave', 'pw')
    expect(await s.confirmTwoFactor('123456')).toEqual(['a', 'b'])
    expect(refreshed).toBe(1)
    expect(s.session.tenant).toBe('acme')
    expect(s.tenantsNeedingTwoFactor()).toEqual([])
  })
})

describe('tenants that ask for two-factor, edge cases', () => {
  const DAVE = { username: 'dave', two_factor: false }
  const IN_GLOBEX = {
    ...SESSION,
    tenant: { slug: 'globex', name: 'Globex', role: 'member' },
    user: DAVE,
  }

  it('refusing a switch leaves the current tenant alone', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, IN_GLOBEX),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
    })
    await s.login('dave', 'pw')
    await expect(s.switchTenant('acme')).rejects.toThrow('asks every member')
    expect(s.session.tenant).toBe('globex')
    expect(s.fetchMock.mock.calls.filter(([url]) => url === '/api/auth/refresh/')).toHaveLength(1)
  })

  it('an expired token in a tenant that started asking moves out, without a retry', async () => {
    let projects = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: DAVE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/auth/2fa/': () => {
        projects += 1
        return projects === 1
          ? jsonResponse(401, { detail: 'expired' })
          : jsonResponse(200, { enabled: false })
      },
      'POST /api/auth/refresh/': (body) =>
        body.tenant
          ? jsonResponse(403, { detail: 'No.', code: 'two_factor_required', tenant: 'acme' })
          : jsonResponse(200, { access: 'acc-none', tenant: null, tenants: SESSION.tenants }),
    })
    await s.login('dave', 'pw')
    // The request was meant for acme: sent again it would run outside it.
    await expect(s.api.get('/auth/2fa/')).rejects.toMatchObject({ status: 401 })
    expect(projects).toBe(1)
    expect(s.session.tenant).toBeNull()
    expect(s.session.access).toBe('acc-none')
  })
})

describe('the account export', () => {
  it('goes out without a tenant: it is the account’s, whichever tenant is open', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/auth/account/export/': (_, init) => {
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, { format: 'tenantkit.account-export' })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.exportAccount()).toEqual({ format: 'tenantkit.account-export' })
  })
})

describe('leaving a tenant that started asking for two-factor', () => {
  it('signs out when the refresh token is dead, rather than stay stuck in it', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
      // Revoked by a password change on another device.
      'POST /api/auth/refresh/': jsonResponse(401, { detail: 'Token is blacklisted' }),
    })
    await s.login('alice', 'pw')
    await expect(s.api.get('/projects/')).rejects.toMatchObject({ status: 403 })
    await vi.waitFor(() => expect(s.isAuthenticated()).toBe(false))
    expect(localStorage.getItem('tenantkit.session')).toBeNull()
  })
})

describe('leaving with a dead token, when another tab signed in elsewhere', () => {
  it('stays in the tenant that tab chose, asking nothing more', async () => {
    let refreshes = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
      'POST /api/auth/refresh/': () => {
        refreshes += 1
        // Meanwhile alice signed in again in another tab, and opened globex there.
        const newer = { access: 'acc-g', refresh: 'ref-g', tenant: 'globex', user: ALICE }
        localStorage.setItem('tenantkit.session', JSON.stringify(newer))
        return jsonResponse(401, { detail: 'Token is blacklisted' })
      },
    })
    await s.login('alice', 'pw')
    await expect(s.api.get('/projects/')).rejects.toMatchObject({ status: 403 })
    await vi.waitFor(() => expect(s.session.refresh).toBe('ref-g'))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(s.session.tenant).toBe('globex')
    expect(refreshes).toBe(1)
  })
})

describe('notifications', () => {
  it('keeps the unread count, and marks read', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/me/notifications/unread/': (body, init) => {
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, { unread: 3 })
      },
      'POST /api/me/notifications/read/': (body) => {
        expect(body).toEqual({ ids: [1] })
        return jsonResponse(200, { unread: 2 })
      },
      'GET /api/me/notifications/?cursor=a%2Bb': jsonResponse(200, { results: [], next: null }),
      'GET /api/me/notifications/?cursor=c&unread=true': jsonResponse(200, {
        results: [1],
        next: null,
      }),
    })
    expect(await s.refreshUnread()).toBe(0) // Signed out: nothing asked.
    await s.login('alice', 'pw')
    expect(await s.refreshUnread()).toBe(3)
    expect(s.session.unread).toBe(3)
    expect(await s.markNotificationsRead([1])).toBe(2)
    expect(await s.listNotifications('a+b')).toEqual({ results: [], next: null })
    expect(await s.listNotifications('c', { unread: true })).toEqual({ results: [1], next: null })
    await s.logout()
    expect(s.session.unread).toBe(0)
  })
})

describe('fixes from a bug hunt', () => {
  const GLOBEX = { ...SESSION, tenant: { slug: 'globex', name: 'Globex', role: 'member' } }

  it('a tenant closed meanwhile moves the session to another one', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(404, {
        detail: "Unknown tenant 'acme'.",
        code: 'unknown_tenant',
      }),
      'POST /api/auth/refresh/': (body, init) => {
        expect(body).toEqual({ refresh: 'ref-1' })
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, GLOBEX)
      },
    })
    await s.login('alice', 'pw')
    await expect(s.api.get('/projects/')).rejects.toThrow('Unknown tenant')
    expect(s.session.tenant).toBe('globex')
  })

  it('a change refused because its tenant was closed says so page-wide', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/projects/': jsonResponse(404, {
        detail: "Unknown tenant 'acme'.",
        code: 'unknown_tenant',
      }),
      'POST /api/auth/refresh/': jsonResponse(200, GLOBEX),
    })
    await s.login('alice', 'pw')
    await expect(s.api.post('/projects/', { name: 'x' })).rejects.toThrow('Unknown tenant')
    expect(s.session.tenant).toBe('globex')
    // The page that sent it now shows Globex and drops the error: told here instead.
    expect(s.session.flash).toBe("Not done in Acme: Unknown tenant 'acme'.")
  })

  it('a switch answered after signing out in another tab does not sign back in', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': () => {
        localStorage.removeItem('tenantkit.session')
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: null }),
        )
        return jsonResponse(200, GLOBEX)
      },
    })
    await s.login('alice', 'pw')
    await expect(s.switchTenant('globex')).rejects.toThrow('did not switch')
    expect(s.session.refresh).toBe(null)
    expect(localStorage.getItem('tenantkit.session')).toBe(null)
  })

  it('recovery codes answered after another person signed in here are not handed over', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/2fa/recovery-codes/': () => {
        const bob = JSON.stringify({
          ...SESSION,
          refresh: 'ref-bob',
          tenant: 'acme',
          user: { id: 99, username: 'bob' },
        })
        localStorage.setItem('tenantkit.session', bob)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: bob }),
        )
        return jsonResponse(200, { recovery_codes: ['aaaa-bbbb'] })
      },
    })
    await s.login('alice', 'pw')
    // Not shown to bob, and said in words about no account.
    await expect(s.newRecoveryCodes('pw', '123456')).rejects.toThrow('session here changed')
  })

  it('an account delete answered after another person signed in leaves them signed in', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/account/delete/': () => {
        const bob = JSON.stringify({
          ...SESSION,
          refresh: 'ref-bob',
          tenant: 'acme',
          user: { id: 99, username: 'bob' },
        })
        localStorage.setItem('tenantkit.session', bob)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: bob }),
        )
        return jsonResponse(200, { closed_tenants: [] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.deleteAccount('pw', '')).toBe(null)
    expect(s.session.refresh).toBe('ref-bob')
  })

  it('leaving a tenant while another tab signs in again still moves out of it', async () => {
    let s
    let asks = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) => {
        asks += 1
        if (asks === 1) {
          // Tab 2 signed in again (same person, same tenant) while this was out.
          const newer = JSON.stringify({
            ...SESSION,
            refresh: 'ref-2',
            tenant: 'acme',
            user: ALICE,
          })
          localStorage.setItem('tenantkit.session', newer)
          window.dispatchEvent(
            new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
          )
          return jsonResponse(401, { detail: 'Token is blacklisted' })
        }
        expect(body.refresh).toBe('ref-2')
        return jsonResponse(200, { ...SESSION, refresh: 'ref-2', tenant: SESSION.tenants[1] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe('globex')
    expect(asks).toBe(2)
  })

  it('an account delete answered after a sign-out still counts as done', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/account/delete/': () => {
        localStorage.removeItem('tenantkit.session')
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: null }),
        )
        return jsonResponse(200, { closed_tenants: ['acme'] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.deleteAccount('pw', '')).toEqual(['acme'])
  })

  it('a switch while another tab signs in again asks again with the new token', async () => {
    let s
    const sent = []
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) => {
        sent.push(body.refresh)
        if (sent.length === 1) {
          const newer = JSON.stringify({
            ...SESSION,
            refresh: 'ref-2',
            tenant: 'acme',
            user: ALICE,
          })
          localStorage.setItem('tenantkit.session', newer)
          window.dispatchEvent(
            new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
          )
        }
        return jsonResponse(200, { ...SESSION, refresh: body.refresh, tenant: SESSION.tenants[1] })
      },
    })
    await s.login('alice', 'pw')
    await s.switchTenant('globex')
    expect(sent).toEqual(['ref-1', 'ref-2'])
    expect(s.session.tenant).toBe('globex')
    expect(s.session.refresh).toBe('ref-2')
  })

  it('a change blocked by a tenant now asking for two-factor is reported once', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'PATCH /api/projects/1/': jsonResponse(401, { detail: 'Token expired.' }),
      'POST /api/auth/refresh/': (body) =>
        body.tenant === 'acme'
          ? jsonResponse(403, {
              detail: 'Acme asks every member to use two-factor sign-in.',
              code: 'two_factor_required',
              tenant: 'acme',
            })
          : jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] }),
    })
    await s.login('alice', 'pw')
    await expect(s.api.patch('/projects/1/', {})).rejects.toThrow()
    expect(s.session.flash).toBe(
      'This page moved away from that tenant while this was being sent, so it was not done.',
    )
  })

  it('a switch refused for a token another tab replaced asks again with the new one', async () => {
    let s
    const sent = []
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) => {
        sent.push(body.refresh)
        if (sent.length === 1) {
          const newer = JSON.stringify({
            ...SESSION,
            refresh: 'ref-2',
            tenant: 'acme',
            user: ALICE,
          })
          localStorage.setItem('tenantkit.session', newer)
          window.dispatchEvent(
            new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
          )
          return jsonResponse(401, { detail: 'Token is blacklisted' })
        }
        return jsonResponse(200, { ...SESSION, refresh: 'ref-2', tenant: SESSION.tenants[1] })
      },
    })
    await s.login('alice', 'pw')
    await s.switchTenant('globex')
    expect(sent).toEqual(['ref-1', 'ref-2'])
    expect(s.session.tenant).toBe('globex')
  })

  it('two changes blocked at once by a tenant asking for two-factor are both reported', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'PATCH /api/projects/1/': jsonResponse(401, { detail: 'Token expired.' }),
      'PATCH /api/projects/2/': jsonResponse(401, { detail: 'Token expired.' }),
      'POST /api/auth/refresh/': (body) =>
        body.tenant === 'acme'
          ? jsonResponse(403, {
              detail: 'Acme asks every member to use two-factor sign-in.',
              code: 'two_factor_required',
              tenant: 'acme',
            })
          : jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] }),
    })
    await s.login('alice', 'pw')
    const results = await Promise.allSettled([
      s.api.patch('/projects/1/', {}),
      s.api.patch('/projects/2/', {}),
    ])
    expect(results.map((r) => r.reason?.data?.code)).toEqual(['tenant_changed', 'tenant_changed'])
    // Said once: both were cut off the same way.
    expect(s.session.flash).toBe(
      'This page moved away from that tenant while this was being sent, so it was not done.',
    )
  })

  it('a leave whose new tenant is closed too does not wait on itself', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': (body, init) =>
        init.headers['X-Tenant'] === 'globex'
          ? jsonResponse(404, { detail: "Unknown tenant 'globex'.", code: 'unknown_tenant' })
          : jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
      'POST /api/auth/refresh/': jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] }),
    })
    await s.login('alice', 'pw')
    const settled = await Promise.race([
      s.api.get('/projects/').then(
        () => 'done',
        () => 'done',
      ),
      new Promise((resolve) => setTimeout(() => resolve('hung'), 500)),
    ])
    expect(settled).toBe('done')
  })

  it('leaving while another tab keeps signing in again still moves out in the end', async () => {
    let s
    let asks = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': () => {
        asks += 1
        if (asks <= 3) {
          // Each try loses to a newer session saved by another tab.
          const newer = JSON.stringify({
            ...SESSION,
            refresh: `ref-${asks + 1}`,
            tenant: 'acme',
            user: ALICE,
          })
          localStorage.setItem('tenantkit.session', newer)
          window.dispatchEvent(
            new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
          )
          return jsonResponse(401, { detail: 'Token is blacklisted' })
        }
        return jsonResponse(200, { ...SESSION, refresh: 'ref-4', tenant: SESSION.tenants[1] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe('globex')
    expect(s.session.tenant).toBe('globex')
  })

  it('an account delete answered after the same person signed in again ends the session', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/account/delete/': () => {
        // Signed out, then alice signed in again, in another tab.
        localStorage.removeItem('tenantkit.session')
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: null }),
        )
        const again = JSON.stringify({ ...SESSION, refresh: 'ref-2', tenant: 'acme', user: ALICE })
        localStorage.setItem('tenantkit.session', again)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: again }),
        )
        return jsonResponse(200, { closed_tenants: [] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.deleteAccount('pw', '')).toEqual([])
    expect(s.session.refresh).toBe(null)
  })

  it('recovery codes answered after a sign-out are still handed over', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/2fa/recovery-codes/': () => {
        localStorage.removeItem('tenantkit.session')
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: null }),
        )
        return jsonResponse(200, { recovery_codes: ['aaaa-bbbb'] })
      },
    })
    await s.login('alice', 'pw')
    // The old codes are gone already: these are the only ones.
    expect(await s.newRecoveryCodes('pw', '123456')).toEqual(['aaaa-bbbb'])
  })

  it('a move made with an older token gets its access token from the newer one', async () => {
    let s
    const sent = []
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) => {
        sent.push(body)
        if (!body.tenant) {
          // Each move out loses to a newer session saved by another tab.
          const newer = JSON.stringify({
            ...SESSION,
            refresh: `ref-${sent.length + 1}`,
            tenant: 'acme',
            user: ALICE,
          })
          localStorage.setItem('tenantkit.session', newer)
          window.dispatchEvent(
            new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
          )
          return jsonResponse(200, { access: 'acc-old', tenant: SESSION.tenants[1] })
        }
        return jsonResponse(200, { access: 'acc-new', tenant: SESSION.tenants[1] })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe('globex')
    await vi.waitFor(() => expect(s.session.access).toBe('acc-new'))
    expect(sent.at(-1)).toEqual({ refresh: s.session.refresh, tenant: 'globex' })
  })

  it('a server error after leaving a tenant keeps the session, in no tenant', async () => {
    let signedOut = false
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(503, { detail: 'Try again.' }),
      'POST /api/auth/logout/': () => {
        signedOut = true
        return jsonResponse(204, null)
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe(null)
    expect(signedOut).toBe(false)
    expect(s.session.refresh).toBe('ref-1')
    expect(s.session.tenant).toBe(null)
  })

  it('refreshing and switching name the tenant in the body only', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body, init) => {
        expect(init.headers['X-Tenant']).toBeUndefined()
        return jsonResponse(200, body.tenant === 'globex' ? GLOBEX : SESSION)
      },
    })
    await s.login('alice', 'pw')
    expect(await s.refreshAccess()).toBe(true)
    await s.switchTenant('globex')
    expect(s.session.tenant).toBe('globex')
  })

  it('accepting into a tenant that asks for two-factor still counts as joined', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, tenant: null }),
      'POST /api/me/invitations/5/accept/': jsonResponse(200, {}),
      'GET /api/tenants/': jsonResponse(200, SESSION.tenants),
      'POST /api/auth/refresh/': jsonResponse(403, {
        detail: 'Acme asks every member to use two-factor sign-in.',
        code: 'two_factor_required',
        tenant: 'acme',
      }),
    })
    await s.login('dave', 'pw')
    expect(await s.acceptInvitation({ id: 5, tenant: 'acme' })).toBe(false)
    expect(s.session.tenant).toBeNull()
  })

  it('notification pages keep their cursor and filter', async () => {
    const urls = []
    const s = await freshSession({
      'GET /api/me/notifications/?cursor=abc&unread=true': () => {
        urls.push('ok')
        return jsonResponse(200, { results: [] })
      },
      'GET /api/me/notifications/': jsonResponse(200, { results: [] }),
    })
    await s.listNotifications('abc', { unread: true })
    await s.listNotifications()
    expect(urls).toEqual(['ok'])
  })
})

describe('fixes from the second pass', () => {
  it('signing out while a change is on its way leaves no message behind', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
      'POST /api/invitations/': async () => {
        await s.logout()
        return jsonResponse(201, {})
      },
    })
    await s.login('alice', 'pw')
    await s.api.post('/invitations/', { user: 'bob' })
    expect(s.session.flash).toBe('')
  })

  it('a late "tenant gone" for a tenant already left keeps the session where it is', async () => {
    let s
    let refreshes = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': () => {
        refreshes += 1
        return jsonResponse(200, {
          access: 'acc-globex',
          tenant: SESSION.tenants[1],
          tenants: SESSION.tenants,
        })
      },
      'POST /api/projects/': async () => {
        await s.switchTenant('globex')
        return jsonResponse(404, { detail: 'Gone.', code: 'unknown_tenant' })
      },
    })
    await s.login('alice', 'pw')
    await expect(s.api.post('/projects/', {})).rejects.toMatchObject({ status: 404 })
    expect(refreshes).toBe(1) // Only the switch: no move out of globex.
    expect(s.session.tenant).toBe('globex')
  })

  it('a password change that answers after a switch keeps the tenant switched to', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) =>
        jsonResponse(200, {
          access: body.refresh === 'ref-new' ? 'acc-globex-new' : 'acc-globex',
          tenant: SESSION.tenants[1],
          tenants: SESSION.tenants,
        }),
      'POST /api/auth/password/': async () => {
        await s.switchTenant('globex')
        return jsonResponse(200, { ...SESSION, access: 'acc-acme-new', refresh: 'ref-new' })
      },
    })
    await s.login('alice', 'pw')
    await s.changePassword('old', 'new')
    expect(s.session.tenant).toBe('globex')
    expect(s.session.access).toBe('acc-globex-new')
    expect(s.session.refresh).toBe('ref-new')
  })

  it('a refresh answer that comes after a tenant switch does not undo the switch', async () => {
    let slow
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': (body) =>
        body.tenant === 'acme'
          ? new Promise((resolve) => (slow = resolve))
          : jsonResponse(200, {
              access: 'acc-globex',
              tenant: SESSION.tenants[1],
              tenants: SESSION.tenants,
            }),
    })
    await s.login('alice', 'pw')
    const refreshing = s.refreshAccess('acme')
    await s.switchTenant('globex')
    slow(jsonResponse(200, { access: 'acc-acme-2', tenant: SESSION.tenant }))
    expect(await refreshing).toBe(false)
    expect(s.session.tenant).toBe('globex')
    expect(s.session.access).toBe('acc-globex')
  })

  it('a change that finishes after a switch is reported page-wide', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(200, {
        access: 'acc-globex',
        tenant: SESSION.tenants[1],
        tenants: SESSION.tenants,
      }),
      'POST /api/invitations/': async () => {
        await s.switchTenant('globex') // While the invitation is on its way.
        return jsonResponse(201, {})
      },
    })
    await s.login('alice', 'pw')
    await s.api.post('/invitations/', { user: 'bob' })
    expect(s.session.flash).toBe('Done in Acme, after this page moved away from it.')
  })

  it('a change that finishes after another tab switched tenant is reported page-wide', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/invitations/': async () => {
        const newer = JSON.stringify({
          ...SESSION,
          tenant: 'globex',
          refresh: 'ref-g',
          user: ALICE,
        })
        localStorage.setItem('tenantkit.session', newer)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
        )
        return jsonResponse(400, { detail: 'Already invited.' })
      },
    })
    await s.login('alice', 'pw')
    await expect(s.api.post('/invitations/', { user: 'bob' })).rejects.toThrow()
    expect(s.session.tenant).toBe('globex')
    expect(s.session.flash).toBe('In Acme, after this page moved away from it: Already invited.')
  })

  it('a move another tab made is reported in words true whatever it did', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/projects/': async () => {
        // Tab 2 left acme and moved to globex (no switch there).
        const newer = JSON.stringify({
          ...SESSION,
          tenant: 'globex',
          refresh: 'ref-g',
          user: ALICE,
        })
        localStorage.setItem('tenantkit.session', newer)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
        )
        return jsonResponse(201, {})
      },
    })
    await s.login('alice', 'pw')
    await s.api.post('/projects/', { name: 'x' })
    expect(s.session.tenant).toBe('globex')
    // Not "you switched": the user did nothing here.
    expect(s.session.flash).toBe('Done in Acme, after this page moved away from it.')
  })

  it('a request whose refresh lost to another tab’s new session is sent again with it', async () => {
    let s
    let saves = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': () => {
        // Tab 2 changed the password while this refresh was out.
        const newer = JSON.stringify({
          ...SESSION,
          access: 'acc-2',
          refresh: 'ref-2',
          tenant: 'acme',
          user: ALICE,
        })
        localStorage.setItem('tenantkit.session', newer)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
        )
        return jsonResponse(401, { detail: 'Token is blacklisted' })
      },
      'PATCH /api/auth/preferences/': (body, init) => {
        saves += 1
        return init.headers.Authorization === 'Bearer acc-2'
          ? jsonResponse(200, {})
          : jsonResponse(401, { detail: 'Token expired.' })
      },
    })
    await s.login('alice', 'pw')
    await s.api.patch('/auth/preferences/', {}, { tenant: false })
    expect(saves).toBe(2)
  })

  it('a late move out of a tenant does not undo a switch made meanwhile', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/tenants/': jsonResponse(200, [SESSION.tenants[1]]),
      'POST /api/auth/refresh/': async (body) => {
        if (body.tenant === 'globex') {
          return jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] })
        }
        // No tenant: the server would pick one; the user switches while it's out.
        await s.switchTenant('globex')
        return jsonResponse(200, { ...SESSION, tenant: null, access: 'acc-none' })
      },
    })
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBe('globex')
    expect(s.session.tenant).toBe('globex')
    expect(s.session.access).not.toBe('acc-none')
  })

  it('a refusal for the tenant just left does not pull the session out of the new one', async () => {
    let s
    let tenantless = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': async (body) => {
        if (body.tenant === 'globex') {
          return jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] })
        }
        if (body.tenant === 'acme') {
          await s.switchTenant('globex') // While acme's refresh is on its way.
          return jsonResponse(403, { detail: "You are not a member of tenant 'acme'." })
        }
        tenantless += 1
        return jsonResponse(200, SESSION)
      },
    })
    await s.login('alice', 'pw')
    expect(await s.refreshAccess('acme')).toBe(false)
    expect(s.session.tenant).toBe('globex')
    expect(tenantless).toBe(0)
  })

  it('a failure after a switch is not hidden by a later success', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(200, {
        access: 'acc-globex',
        tenant: SESSION.tenants[1],
        tenants: SESSION.tenants,
      }),
      'POST /api/invitations/': async () => {
        await s.switchTenant('globex')
        return jsonResponse(400, { detail: 'Already invited.' })
      },
      'POST /api/projects/': async () => {
        await held
        return jsonResponse(201, {})
      },
    })
    let release
    const held = new Promise((resolve) => (release = resolve))
    await s.login('alice', 'pw')
    // Both sent for acme before the switch; the success is answered last.
    const creating = s.api.post('/projects/', { name: 'x' })
    await s.api.post('/invitations/', { user: 'bob' }).catch(() => {})
    release()
    await creating
    expect(s.session.flash).toBe('In Acme, after this page moved away from it: Already invited.')
  })

  it('late secrets are all kept, and none outlives the session', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.login('alice', 'pw')
    const sent = s.session.sessionId
    s.showKeepsake('API key', 'tk_1', 'Acme', sent)
    s.showKeepsake('Invite link', 'https://x/join', 'Acme', sent)
    expect(s.session.keepsakes.map((k) => k.value)).toEqual(['tk_1', 'https://x/join'])
    await s.logout()
    expect(s.session.keepsakes).toEqual([])
    // A key that comes back after sign-out is not shown on the login page.
    s.showKeepsake('API key', 'tk_2', 'Acme', sent)
    expect(s.session.keepsakes).toEqual([])
    // Nor after someone else signs in here.
    await s.login('alice', 'pw')
    s.showKeepsake('API key', 'tk_2', 'Acme', sent)
    expect(s.session.keepsakes).toEqual([])
  })

  it('taking up another person’s session drops what this one was shown', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.login('alice', 'pw')
    s.showKeepsake('API key', 'tk_1', 'Acme', s.session.sessionId)
    const newer = JSON.stringify({
      ...SESSION,
      refresh: 'ref-b',
      tenant: 'acme',
      user: { id: 99, username: 'bob' },
    })
    localStorage.setItem('tenantkit.session', newer)
    window.dispatchEvent(new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }))
    expect(s.session.user.username).toBe('bob')
    expect(s.session.keepsakes).toEqual([])
  })

  it('closing a tenant and switching before it answers stays in the tenant switched to', async () => {
    let s
    let tenantless = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/tenants/': jsonResponse(200, [SESSION.tenants[1]]),
      'POST /api/auth/refresh/': (body) => {
        if (!body.tenant) tenantless += 1
        return jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] })
      },
      'POST /api/tenant/close/': async () => {
        await s.switchTenant('globex')
        return jsonResponse(204, null)
      },
    })
    await s.login('alice', 'pw')
    expect(await s.closeTenant('acme', 'pw')).toBe('globex')
    expect(s.session.tenant).toBe('globex')
    expect(tenantless).toBe(0)
    expect(s.session.tenants.map((t) => t.slug)).toEqual(['globex'])
  })

  it('a password change that answers after signing out does not sign back in', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
      'POST /api/auth/refresh/': jsonResponse(200, SESSION),
      'POST /api/auth/password/': async () => {
        await s.logout()
        return jsonResponse(200, { ...SESSION, refresh: 'ref-new', user: ALICE })
      },
    })
    await s.login('alice', 'pw')
    await s.changePassword('old', 'new')
    expect(s.session.refresh).toBe(null)
    expect(localStorage.getItem('tenantkit.session')).toBe(null)
  })

  it('a refresh refused for the token another tab replaced meanwhile keeps the session', async () => {
    let s
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': () => {
        // Another tab changed the password while this refresh was out.
        const newer = JSON.stringify({ ...SESSION, refresh: 'ref-2', tenant: 'acme', user: ALICE })
        localStorage.setItem('tenantkit.session', newer)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
        )
        return jsonResponse(401, { detail: 'Token is blacklisted' })
      },
    })
    await s.login('alice', 'pw')
    await s.refreshAccess()
    expect(s.session.refresh).toBe('ref-2')
    expect(localStorage.getItem('tenantkit.session')).not.toBe(null)
  })

  it('a request that names no tenant is sent again when a switch came during its refresh', async () => {
    let s
    let marked = 0
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': async (body) => {
        if (body.tenant === 'globex') {
          return jsonResponse(200, { ...SESSION, access: 'acc-globex', tenant: SESSION.tenants[1] })
        }
        await s.switchTenant('globex') // While this refresh is out.
        return jsonResponse(200, SESSION)
      },
      'POST /api/me/notifications/read/': () => {
        marked += 1
        return marked === 1
          ? jsonResponse(401, { detail: 'Token expired.' })
          : jsonResponse(200, { unread: 0 })
      },
    })
    await s.login('alice', 'pw')
    await s.api.post('/me/notifications/read/', {}, { tenant: false })
    expect(marked).toBe(2)
    expect(s.session.tenant).toBe('globex')
    expect(s.session.access).toBe('acc-globex')
  })

  it('account changes name no tenant, so a switch while one is out is not reported', async () => {
    let s
    let header
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/refresh/': jsonResponse(200, { ...SESSION, tenant: SESSION.tenants[1] }),
      'POST /api/auth/2fa/disable/': async (body, init) => {
        header = init.headers['X-Tenant']
        await s.switchTenant('globex')
        return jsonResponse(204, null)
      },
    })
    await s.login('alice', 'pw')
    await s.disableTwoFactor('pw', '123456')
    expect(header).toBeUndefined()
    expect(s.session.flash).toBe('')
  })

  it('a password change answered after another person signed in here is not applied', async () => {
    let s
    const BOB = { id: 99, username: 'bob' }
    s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/password/': () => {
        const newer = JSON.stringify({ ...SESSION, refresh: 'ref-bob', tenant: 'acme', user: BOB })
        localStorage.setItem('tenantkit.session', newer)
        window.dispatchEvent(
          new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }),
        )
        return jsonResponse(200, { ...SESSION, refresh: 'ref-alice-2', user: ALICE })
      },
    })
    await s.login('alice', 'pw')
    await s.changePassword('old', 'new')
    expect(s.session.user.username).toBe('bob')
    expect(s.session.refresh).toBe('ref-bob')
  })

  it('closing a tenant from its own subdomain revokes the session on the server', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: 'acme' }),
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/tenant/close/': jsonResponse(204, null),
    })
    await s.detectHostTenant()
    await s.login('alice', 'pw')
    expect(await s.closeTenant('acme', 'pw')).toBeNull()
    expect(s.isAuthenticated()).toBe(false)
    // In the close itself: afterwards this address no longer answers.
    const close = s.fetchMock.mock.calls.find(([url]) => url === '/api/tenant/close/')
    expect(JSON.parse(close[1].body).refresh).toBe('ref-1')
  })

  it('a superseded theme load hands back the newest theme, not the old one', async () => {
    let slow
    let calls = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': () => {
        calls += 1 // 1 is the sign-in's own load.
        if (calls === 3) return new Promise((resolve) => (slow = resolve))
        return jsonResponse(200, { ...THEME, primary_color: calls === 2 ? '#000000' : '#445566' })
      },
    })
    await s.login('alice', 'pw')
    const first = s.loadTheme() // Answers first, but is no longer the newest...
    const second = s.loadTheme()
    let firstTheme = null
    first.then((theme) => (firstTheme = theme))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(firstTheme).toBeNull() // ...so it waits for the newest one.
    slow(jsonResponse(200, { ...THEME, primary_color: '#445566' }))
    expect((await first).primary_color).toBe('#445566')
    expect((await second).primary_color).toBe('#445566')
  })

  it('a theme load still on its way does not paint over a preview', async () => {
    let slow
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': () =>
        slow ? new Promise((resolve) => (slow = resolve)) : jsonResponse(200, THEME),
    })
    await s.login('alice', 'pw')
    slow = true
    const pending = s.loadTheme()
    s.setTheme({ primary_color: '#abcdef' })
    slow(jsonResponse(200, THEME))
    await pending
    expect(s.session.theme.primary_color).toBe('#ABCDEF')
  })

  it('adopting another tab’s session in another tenant brands the page for it', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': (body, init) =>
        jsonResponse(
          200,
          init.headers['X-Tenant'] === 'globex'
            ? { tenant: 'globex', tenant_name: 'Globex' }
            : THEME,
        ),
    })
    await s.login('alice', 'pw')
    const newer = JSON.stringify({
      access: 'acc-g',
      refresh: 'ref-g',
      tenant: 'globex',
      tenants: SESSION.tenants,
      user: ALICE,
    })
    localStorage.setItem('tenantkit.session', newer)
    window.dispatchEvent(new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }))
    await vi.waitFor(() => expect(s.session.themeTenantName).toBe('Globex'))
  })

  it('signing out on the main site drops the tenant name from the page', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.login('alice', 'pw')
    expect(s.session.themeTenantName).toBe('Acme')
    await s.logout()
    expect(s.session.themeTenantName).toBeNull()
    expect(document.title).toBe('tenantkit')
  })

  it('accepting an invitation on another tenant’s subdomain joins without moving', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: 'acme' }),
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, tenant: null, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/me/invitations/3/accept/': jsonResponse(200, {}),
      'GET /api/tenants/': jsonResponse(200, SESSION.tenants),
    })
    await s.detectHostTenant()
    await s.login('alice', 'pw')
    expect(await s.acceptInvitation({ id: 3, tenant: 'globex' })).toBe(false)
    expect(s.session.tenant).toBeNull()
  })

  it('a late theme answer for the tenant before a switch is dropped', async () => {
    let slow
    let calls = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': () => {
        calls += 1
        if (calls === 2) return new Promise((resolve) => (slow = resolve))
        return jsonResponse(200, calls === 1 ? THEME : { tenant: 'globex', tenant_name: 'Globex' })
      },
    })
    await s.login('alice', 'pw')
    const first = s.loadTheme() // Still for acme...
    await s.loadTheme() // ...when the next one, for globex, comes back.
    slow(jsonResponse(200, THEME))
    await first
    expect(s.session.themeTenantName).toBe('Globex')
  })

  it('joining by link into a tenant that asks for two-factor still counts as joined', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/join/tok/': jsonResponse(201, { slug: 'initech' }),
      'GET /api/tenants/': jsonResponse(200, SESSION.tenants),
      'POST /api/auth/refresh/': jsonResponse(403, {
        detail: 'Turn on two-factor first.',
        code: 'two_factor_required',
        tenant: 'initech',
      }),
    })
    await s.login('alice', 'pw')
    expect(await s.joinWithLink('tok')).toEqual({
      slug: 'initech',
      entered: false,
      reason: 'two_factor',
    })
    expect(s.session.tenant).toBe('acme')
  })

  const GLOBEX = { ...SESSION, tenant: { slug: 'globex', name: 'Globex', role: 'member' } }

  it('someone removed from their tenant moves out of it', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': jsonResponse(401, {
        detail: 'You are no longer a member of this tenant.',
        code: 'membership_revoked',
      }),
      'POST /api/auth/refresh/': (body) =>
        body.tenant === 'acme'
          ? jsonResponse(403, { detail: "You are not a member of tenant 'acme'." })
          : jsonResponse(200, GLOBEX),
    })
    await s.login('alice', 'pw')
    await expect(s.api.get('/projects/')).rejects.toThrow('no longer a member')
    expect(s.session.tenant).toBe('globex')
    // Not retried in the other tenant: it was meant for acme.
    expect(s.fetchMock.mock.calls.filter(([url]) => url === '/api/projects/')).toHaveLength(1)
  })

  it('a revoked refresh token takes the newer session another tab saved', async () => {
    let projects = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': (body, init) => {
        projects += 1
        return init.headers.Authorization === 'Bearer acc-new'
          ? jsonResponse(200, [])
          : jsonResponse(401, { detail: 'Token expired.' })
      },
      'POST /api/auth/refresh/': jsonResponse(401, { detail: 'Token is blacklisted' }),
    })
    await s.login('alice', 'pw')
    // Another tab changed the password and saved its new session.
    localStorage.setItem(
      'tenantkit.session',
      JSON.stringify({
        ...JSON.parse(localStorage.getItem('tenantkit.session')),
        access: 'acc-new',
        refresh: 'ref-new',
      }),
    )
    expect(await s.api.get('/projects/')).toEqual([])
    expect(projects).toBe(2)
    expect(s.isAuthenticated()).toBe(true)
    expect(localStorage.getItem('tenantkit.session')).toContain('ref-new')
  })

  it('a session another tab saved for someone else is taken, but the request is not sent again', async () => {
    let projects = 0
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/projects/': () => {
        projects += 1
        return jsonResponse(401, { detail: 'Token expired.' })
      },
      'POST /api/auth/refresh/': jsonResponse(401, { detail: 'Token is blacklisted' }),
    })
    await s.login('alice', 'pw')
    localStorage.setItem(
      'tenantkit.session',
      JSON.stringify({
        access: 'acc-bob',
        refresh: 'ref-bob',
        tenant: 'globex',
        tenants: SESSION.tenants,
        user: { id: 2, username: 'bob' },
      }),
    )
    await expect(s.api.get('/projects/')).rejects.toMatchObject({ status: 401 })
    expect(projects).toBe(1)
    expect(s.session.user.username).toBe('bob')
  })

  it('signing out in another tab signs this one out too', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.login('alice', 'pw')
    localStorage.removeItem('tenantkit.session')
    window.dispatchEvent(new StorageEvent('storage', { key: 'tenantkit.session', newValue: null }))
    expect(s.isAuthenticated()).toBe(false)
    expect(localStorage.getItem('tenantkit.session')).toBeNull()
  })

  it('leaving a tenant from its own subdomain signs out here', async () => {
    const s = await freshSession({
      'GET /api/tenant/current/': jsonResponse(200, { tenant: 'acme' }),
      'POST /api/auth/login/': jsonResponse(200, { ...SESSION, user: ALICE }),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.detectHostTenant()
    await s.login('alice', 'pw')
    expect(await s.afterLeavingTenant()).toBeNull()
    expect(s.isAuthenticated()).toBe(false)
    const urls = s.fetchMock.mock.calls.map(([url]) => url)
    expect(urls.some((u) => u.includes('/auth/refresh/'))).toBe(false)
  })

  it('takes up a session another tab saves', async () => {
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
    })
    await s.login('alice', 'pw')
    const newer = JSON.stringify({ access: 'a2', refresh: 'r2', tenant: 'globex', tenants: [] })
    // Another tab writes it; this tab hears of it from the storage event.
    localStorage.setItem('tenantkit.session', newer)
    window.dispatchEvent(new StorageEvent('storage', { key: 'tenantkit.session', newValue: newer }))
    expect(s.session.tenant).toBe('globex')
    expect(s.session.refresh).toBe('r2')
  })
})

describe('answers for a session signed out meanwhile', () => {
  it('leave the tenant list and the unread badge alone', async () => {
    let tenants, unread
    const s = await freshSession({
      'POST /api/auth/login/': jsonResponse(200, SESSION),
      'GET /api/tenant/theme/': jsonResponse(200, THEME),
      'GET /api/tenants/': () => new Promise((resolve) => (tenants = resolve)),
      'GET /api/me/notifications/unread/': () => new Promise((resolve) => (unread = resolve)),
      'POST /api/auth/logout/': jsonResponse(204, null),
    })
    await s.login('alice', 'pw')
    const listing = s.loadTenants()
    const counting = s.refreshUnread()
    await vi.waitFor(() => expect(tenants && unread).toBeTruthy())
    await s.logout()
    tenants(jsonResponse(200, [{ slug: 'secret', name: 'Secret', role: 'owner' }]))
    unread(jsonResponse(200, { unread: 9 }))
    await Promise.all([listing, counting])
    expect(s.session.tenants).toEqual([])
    expect(s.session.unread).toBe(0)
    expect(localStorage.getItem('tenantkit.session') ?? '').not.toContain('secret')
  })
})
