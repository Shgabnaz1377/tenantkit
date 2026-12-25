import { describe, expect, it, vi } from 'vitest'
import { ApiError, createApiClient } from '../src/api/client.js'

function jsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

describe('createApiClient', () => {
  it('sends JSON, bearer token and X-Tenant header', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(201, { id: 1 }))
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => 'acme',
      fetchImpl,
    })

    await expect(api.post('/projects/', { name: 'x' })).resolves.toEqual({ id: 1 })

    const [url, init] = fetchImpl.mock.calls[0]
    expect(url).toBe('/api/projects/')
    expect(init.method).toBe('POST')
    expect(init.body).toBe('{"name":"x"}')
    expect(init.headers).toMatchObject({
      Authorization: 'Bearer tok',
      'X-Tenant': 'acme',
      'Content-Type': 'application/json',
    })
  })

  it('adds extra headers, and keeps them on the retry after a refresh', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(401, {}))
      .mockResolvedValueOnce(jsonResponse(200, { id: 1 }))
    const api = createApiClient({
      getAccessToken: () => 'tok',
      onUnauthorized: async () => true,
      fetchImpl,
    })
    await api.patch('/projects/1/', { name: 'x' }, { headers: { 'If-Match': '"3"' } })
    expect(fetchImpl.mock.calls.map(([, init]) => init.headers['If-Match'])).toEqual(['"3"', '"3"'])
  })

  it('returns a Blob for downloads, but still throws JSON errors', async () => {
    const file = new Blob(['a,b\n'])
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, blob: async () => file })
      .mockResolvedValueOnce(jsonResponse(429, { detail: 'Slow down.' }))
    const api = createApiClient({ fetchImpl })
    await expect(api.get('/audit/export/', { blob: true })).resolves.toBe(file)
    expect(fetchImpl.mock.calls[0][1].headers.Accept).toBe('*/*')
    await expect(api.get('/audit/export/', { blob: true })).rejects.toThrow('Slow down.')
  })

  it('can skip the token and the tenant header', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(200, {}))
    const api = createApiClient({ getAccessToken: () => 'tok', getTenant: () => 'acme', fetchImpl })
    await api.get('/tenant/theme/', { auth: false, tenant: false })
    const { headers } = fetchImpl.mock.calls[0][1]
    expect(headers.Authorization).toBeUndefined()
    expect(headers['X-Tenant']).toBeUndefined()
  })

  it('refreshes once on 401 and retries the request', async () => {
    let token = 'expired'
    const fetchImpl = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(401, { detail: 'expired' }))
      .mockResolvedValueOnce(jsonResponse(200, { ok: true }))
    const onUnauthorized = vi.fn(async () => {
      token = 'fresh'
      return true
    })
    const api = createApiClient({ getAccessToken: () => token, fetchImpl, onUnauthorized })

    await expect(api.get('/auth/me/')).resolves.toEqual({ ok: true })
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(fetchImpl.mock.calls[1][1].headers.Authorization).toBe('Bearer fresh')
  })

  it('does not loop when the retried request is still 401', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(401, { detail: 'nope' }))
    const onUnauthorized = vi.fn(async () => true)
    const api = createApiClient({ getAccessToken: () => 't', fetchImpl, onUnauthorized })

    await expect(api.get('/x/')).rejects.toMatchObject({ status: 401, message: 'nope' })
    expect(fetchImpl).toHaveBeenCalledTimes(2)
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
  })

  it('turns field errors into a readable message', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValue(jsonResponse(400, { name: ['A project with this name already exists.'] }))
    const api = createApiClient({ fetchImpl })
    const error = await api.post('/projects/', { name: 'dup' }).catch((e) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error.message).toBe('name: A project with this name already exists.')
  })

  it('returns null for 204 responses', async () => {
    const fetchImpl = vi.fn().mockResolvedValue({ ok: true, status: 204, json: async () => null })
    const api = createApiClient({ fetchImpl })
    await expect(api.delete('/projects/1/')).resolves.toBeNull()
  })
})

describe('fieldErrors', () => {
  it('joins DRF field messages and ignores detail', async () => {
    const { fieldErrors } = await import('../src/api/client.js')
    const error = new ApiError(400, { email: ['Taken.', 'Really.'], detail: 'x', code: 'y' })
    expect(fieldErrors(error)).toEqual({ email: 'Taken. Really.' })
    expect(fieldErrors(new ApiError(400, { code: ['Wrong.'] }))).toEqual({ code: 'Wrong.' })
    expect(fieldErrors(new ApiError(500, null))).toEqual({})
    expect(fieldErrors(new Error('network'))).toEqual({})
  })

  it('reads the facts beside a named error as no field errors', async () => {
    const { fieldErrors } = await import('../src/api/client.js')
    const limit = { detail: 'Limit reached.', code: 'plan_limit', resource: 'webhooks', limit: 1 }
    expect(fieldErrors(new ApiError(403, limit))).toEqual({})
    const twoFactor = { detail: 'Turn on two-factor.', code: 'two_factor_required', tenant: 'acme' }
    expect(fieldErrors(new ApiError(403, twoFactor))).toEqual({})
    // Without a named error, a message given as one string is still a field's.
    expect(fieldErrors(new ApiError(400, { name: 'Choose a name.' }))).toEqual({
      name: 'Choose a name.',
    })
  })

  it('tells onError about a failed request before throwing', async () => {
    const fetchImpl = vi
      .fn()
      .mockResolvedValue(jsonResponse(403, { detail: 'No.', code: 'two_factor_required' }))
    const seen = []
    const api = createApiClient({ fetchImpl, onError: async (e) => seen.push(e.data.code) })
    await expect(api.get('/projects/')).rejects.toThrow('No.')
    expect(seen).toEqual(['two_factor_required'])
  })

  it('does not retry in another tenant after a switch during the refresh', async () => {
    const onError = vi.fn()
    let tenant = 'acme'
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(401, {}))
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      onUnauthorized: async () => {
        tenant = 'globex' // The user switched while the token was refreshed.
        return true
      },
      onError,
      fetchImpl,
    })
    await expect(api.patch('/tenant/security/', {})).rejects.toMatchObject({
      status: 401,
      data: { code: 'tenant_changed' },
    })
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    // Told to the app too (it shows the message whatever page is up).
    expect(onError.mock.calls[0][0].data.code).toBe('tenant_changed')
  })

  it('does not refresh for a request whose tenant was already left', async () => {
    let tenant = 'acme'
    const onUnauthorized = vi.fn(async () => true)
    const fetchImpl = vi.fn(async () => {
      tenant = 'globex' // Switched while the request was out.
      return jsonResponse(401, {})
    })
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      onUnauthorized,
      fetchImpl,
    })
    await expect(api.post('/api-keys/', {})).rejects.toMatchObject({
      status: 401,
      data: { code: 'tenant_changed' },
    })
    expect(onUnauthorized).not.toHaveBeenCalled()
    expect(fetchImpl).toHaveBeenCalledTimes(1)
  })

  it('reports a change that finishes after its tenant was left, not a read', async () => {
    let tenant = 'acme'
    const settled = vi.fn()
    const fetchImpl = vi.fn(async (url) => {
      tenant = 'globex'
      return url.startsWith('/api/bad')
        ? jsonResponse(400, { detail: 'No.' })
        : jsonResponse(200, {})
    })
    const api = createApiClient({
      getTenant: () => tenant,
      onSettledElsewhere: settled,
      fetchImpl,
    })
    await api.post('/members/', {})
    tenant = 'acme'
    await api.get('/members/')
    tenant = 'acme'
    await expect(api.patch('/bad/', {})).rejects.toMatchObject({ status: 400 })
    expect(settled.mock.calls.map(([{ tenant: t, error }]) => [t, error?.message ?? null])).toEqual(
      [
        ['acme', null],
        ['acme', 'No.'],
      ],
    )
  })

  it('says nothing when the session ended meanwhile (signed out, say)', async () => {
    let tenant = 'acme'
    let sessionId = 0
    const settled = vi.fn()
    const onError = vi.fn()
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      getSessionId: () => sessionId,
      onUnauthorized: async () => {
        tenant = null // The refresh token was dead: signed out.
        sessionId += 1
        return false
      },
      onSettledElsewhere: settled,
      onError,
      fetchImpl: vi.fn(async () => jsonResponse(401, { detail: 'Expired.' })),
    })
    await expect(api.post('/projects/', {})).rejects.toMatchObject({ status: 401 })
    expect(settled).not.toHaveBeenCalled()
    expect(onError.mock.calls[0][0].data.code).toBeUndefined()
  })

  it('a request sent in no tenant is not "elsewhere" once a tenant is entered', async () => {
    let tenant = null
    const settled = vi.fn()
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      onSettledElsewhere: settled,
      fetchImpl: vi.fn(async () => {
        tenant = 'acme' // Entered a tenant (accepting an invitation) meanwhile.
        return jsonResponse(200, {})
      }),
    })
    await api.post('/me/invitations/7/decline/', {})
    expect(settled).not.toHaveBeenCalled()
  })

  it('a request sent in no tenant may go again after a refresh, whatever moved', async () => {
    const onUnauthorized = vi.fn(async () => true)
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => null,
      onUnauthorized,
      fetchImpl: vi
        .fn()
        .mockResolvedValueOnce(jsonResponse(401, {}))
        .mockResolvedValueOnce(jsonResponse(200, [])),
    })
    await api.get('/tenants/')
    expect(onUnauthorized).toHaveBeenCalledWith({ pinned: false })
  })

  it('reports a change finished after the session moved on its own (removed, say)', async () => {
    let tenant = 'acme'
    const settled = vi.fn()
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      onSettledElsewhere: settled,
      fetchImpl: vi.fn(async () => {
        tenant = 'globex' // Removed from acme meanwhile: moved, no switch.
        return jsonResponse(400, { detail: 'No.' })
      }),
    })
    await expect(api.post('/api-keys/', {})).rejects.toThrow('No.')
    expect(settled).toHaveBeenCalledWith(expect.objectContaining({ tenant: 'acme' }))
  })

  it('a change refused by a dead token after being removed says it was not done', async () => {
    let tenant = 'acme'
    const onError = vi.fn()
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      onUnauthorized: async () => {
        tenant = 'globex' // Removed from acme: the refresh moved the session on.
        return false
      },
      onError,
      fetchImpl: vi.fn(async () => jsonResponse(401, { detail: 'Given token not valid' })),
    })
    await expect(api.post('/projects/', {})).rejects.toMatchObject({
      data: { code: 'tenant_changed' },
    })
    expect(onError.mock.calls[0][0].message).not.toContain('token')
  })

  it('says nothing to a session that began after the request was sent', async () => {
    let tenant = 'acme'
    let sessionId = 0
    const settled = vi.fn()
    const api = createApiClient({
      getAccessToken: () => 'tok',
      getTenant: () => tenant,
      getSessionId: () => sessionId,
      onSettledElsewhere: settled,
      fetchImpl: vi.fn(async () => {
        // Signed out, and someone else signed in and switched, before the answer.
        sessionId += 1
        tenant = 'globex'
        return jsonResponse(201, {})
      }),
    })
    await api.post('/projects/', {})
    expect(settled).not.toHaveBeenCalled()
  })
})
