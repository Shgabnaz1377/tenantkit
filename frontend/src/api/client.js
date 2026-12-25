// Small fetch wrapper: JSON in/out, bearer token, X-Tenant header, and one
// transparent retry after refreshing an expired access token.

export class ApiError extends Error {
  constructor(status, data) {
    super(ApiError.messageFrom(status, data))
    this.name = 'ApiError'
    this.status = status
    this.data = data
  }

  static messageFrom(status, data) {
    if (data && typeof data === 'object') {
      if (typeof data.detail === 'string') return data.detail
      const [field, errors] = Object.entries(data)[0] ?? []
      if (field) return `${field}: ${[].concat(errors).join(' ')}`
    }
    return `Request failed with status ${status}`
  }
}

export function createApiClient({
  baseUrl = '/api',
  getAccessToken = () => null,
  getTenant = () => null,
  // Goes up when the session ends or another person's is taken up: an answer to a
  // request sent before that is no longer this session's to tell about.
  getSessionId = () => 0,
  onUnauthorized = null,
  onError = null,
  // Called when a change (not a GET) finishes after the tenant it was sent for
  // was left: the page that sent it shows another tenant by then.
  onSettledElsewhere = null,
  fetchImpl = (...args) => globalThis.fetch(...args),
} = {}) {
  async function request(
    method,
    path,
    body,
    {
      retry = true,
      auth = true,
      tenant: withTenant = true,
      blob = false,
      headers: extraHeaders = {},
    } = {},
  ) {
    const headers = { Accept: blob ? '*/*' : 'application/json', ...extraHeaders }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const token = auth ? getAccessToken() : null
    if (token) headers.Authorization = `Bearer ${token}`
    const tenant = withTenant ? getTenant() : null
    if (tenant) headers['X-Tenant'] = tenant
    const sessionId = getSessionId()

    const response = await fetchImpl(`${baseUrl}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })

    // The tenant the request was for is no longer the session's (for any reason).
    // A request that named no tenant (none was open) is not for one, so never moved.
    const moved = () => withTenant && tenant != null && getTenant() !== tenant

    if (response.status === 401 && token && retry && onUnauthorized) {
      // A retry after the refresh would run in the tenant switched to: refuse,
      // whether the switch came before the refresh or during it.
      const refreshed = !moved() && (await onUnauthorized({ pinned: withTenant && tenant != null }))
      if (refreshed && !moved()) {
        return request(method, path, body, {
          retry: false,
          auth,
          tenant: withTenant,
          blob,
          headers: extraHeaders,
        })
      }
      // Any move but a sign-out (a switch, or removed meanwhile): the raw token
      // error would say nothing useful about it.
      if (moved() && getSessionId() === sessionId && method !== 'GET') {
        const error = new ApiError(401, {
          detail:
            'This page moved away from that tenant while this was being sent, so it was not done.',
          code: 'tenant_changed',
        })
        // Told through onError too: the page that sent it shows another tenant
        // now and drops its own errors. (A read is just dropped: nothing to tell.)
        if (onError) await onError(error, { tenant, method })
        throw error
      }
    }

    if (blob && response.ok) return response.blob()
    const data = response.status === 204 ? null : await response.json().catch(() => null)
    // After the body: a move that finished while it was read counts too. Any move
    // counts here, a switch or not (removed from the tenant, say): the page that
    // sent it drops outcomes for a tenant it no longer shows. Not a sign-out.
    const elsewhere =
      method !== 'GET' && moved() && getSessionId() === sessionId && onSettledElsewhere
    if (!response.ok) {
      const error = new ApiError(response.status, data)
      if (elsewhere) onSettledElsewhere({ tenant, error })
      if (onError) await onError(error, { tenant, method })
      throw error
    }
    if (elsewhere) onSettledElsewhere({ tenant, error: null })
    return data
  }

  return {
    request,
    get: (path, options) => request('GET', path, undefined, options),
    post: (path, body, options) => request('POST', path, body, options),
    put: (path, body, options) => request('PUT', path, body, options),
    patch: (path, body, options) => request('PATCH', path, body, options),
    delete: (path, options) => request('DELETE', path, undefined, options),
  }
}

/**
 * DRF validation errors ({field: [messages]}) as {field: 'joined message'}.
 * Anything that isn't a field error (e.g. {detail}) yields {}.
 */
export function fieldErrors(error) {
  const data = error?.data
  if (!data || typeof data !== 'object' || Array.isArray(data)) return {}
  // A string `code` names the error (e.g. "plan_limit"); a list is a field called
  // code. Next to a named error, only lists are field messages: its other keys (a
  // plan limit's `resource` and `limit`, say) are facts about it.
  const named = typeof data.code === 'string'
  const result = {}
  for (const [field, messages] of Object.entries(data)) {
    if (field === 'detail') continue
    if (named && !Array.isArray(messages)) continue
    result[field] = [].concat(messages).join(' ')
  }
  return result
}
