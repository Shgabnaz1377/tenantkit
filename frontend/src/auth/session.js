// Session store: tokens, current tenant, tenant list and theme.
//
// The refresh token is the SSO credential: it is exchanged for an access
// token scoped to one tenant, so switching tenant never asks for a password.

import { reactive, readonly } from 'vue'
import { createApiClient } from '../api/client.js'
import { applyTheme, resetTheme, resolveTheme } from '../theme/applyTheme.js'

const STORAGE_KEY = 'tenantkit.session'

function load() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY)) ?? {}
  } catch {
    return {}
  }
}

const saved = load()

const state = reactive({
  access: saved.access ?? null,
  refresh: saved.refresh ?? null,
  tenant: saved.tenant ?? null,
  tenants: saved.tenants ?? [],
  theme: resolveTheme(),
  themeTenantName: null,
  // Tenant named by the page's own subdomain (acme.example.com), if any.
  hostTenant: null,
})

function persist() {
  try {
    if (state.refresh) {
      const { access, refresh, tenant, tenants } = state
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ access, refresh, tenant, tenants }))
    } else {
      localStorage.removeItem(STORAGE_KEY)
    }
  } catch {
    // Storage can be unavailable (private mode); the session then lasts one page load.
  }
}

export const api = createApiClient({
  getAccessToken: () => state.access,
  getTenant: () => state.tenant,
  onUnauthorized: () => refreshAccess(),
})

function applySession(data) {
  if (data.access) state.access = data.access
  if (data.refresh) state.refresh = data.refresh
  if (data.tenant) state.tenant = data.tenant.slug
  if (data.tenants) state.tenants = data.tenants
  persist()
}

export const session = readonly(state)

export function isAuthenticated() {
  return Boolean(state.refresh && state.access)
}

export function currentMembership() {
  return state.tenants.find((t) => t.slug === state.tenant) ?? null
}

export function canManageTenant() {
  const role = currentMembership()?.role
  return role === 'owner' || role === 'admin'
}

/**
 * Ask the API which tenant the page's host resolves to, without sending
 * X-Tenant or a token. On a tenant subdomain the session is pinned to it.
 */
export async function detectHostTenant() {
  try {
    const theme = await api.get('/tenant/theme/', { auth: false, tenant: false })
    state.hostTenant = theme.tenant
  } catch {
    state.hostTenant = null
  }
  return state.hostTenant
}

export async function loadTheme() {
  try {
    const theme = await api.get('/tenant/theme/')
    state.theme = resolveTheme(theme)
    state.themeTenantName = theme.tenant_name
  } catch {
    // No tenant for this request (e.g. plain localhost before login): defaults.
    state.theme = resolveTheme()
    state.themeTenantName = null
  }
  applyTheme(state.theme)
  return state.theme
}

/** Preview or adopt a theme locally (the Branding page uses this while editing). */
export function setTheme(theme) {
  state.theme = resolveTheme(theme)
  applyTheme(state.theme)
}

export async function login(username, password, tenant) {
  const body = { username, password }
  const target = state.hostTenant ?? tenant
  if (target) body.tenant = target
  const data = await api.post('/auth/login/', body, { auth: false })
  applySession(data)
  await loadTheme()
  return data
}

/** Exchange the refresh token for an access token (optionally for another tenant). */
export async function refreshAccess(tenant = state.tenant) {
  if (!state.refresh) return false
  try {
    const body = { refresh: state.refresh }
    if (tenant) body.tenant = tenant
    applySession(await api.post('/auth/refresh/', body, { auth: false, retry: false }))
    return true
  } catch (error) {
    if (error.status === 401) logout()
    return false
  }
}

export async function switchTenant(slug) {
  if (slug === state.tenant) return
  if (state.hostTenant) {
    throw new Error(`This page is pinned to '${state.hostTenant}' by its subdomain.`)
  }
  const body = { refresh: state.refresh, tenant: slug }
  // Throws (403) if the user is not a member: the current session stays untouched.
  applySession(await api.post('/auth/refresh/', body, { auth: false, retry: false }))
  await loadTheme()
}

export async function loadTenants() {
  state.tenants = await api.get('/tenants/')
  persist()
  return state.tenants
}

export async function createTenant(slug, name) {
  const membership = await api.post('/tenants/', { slug, name })
  await loadTenants()
  return membership
}

export function logout() {
  state.access = null
  state.refresh = null
  state.tenant = null
  state.tenants = []
  persist()
  resetTheme()
  state.theme = resolveTheme()
}
