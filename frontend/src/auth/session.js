// Session store: tokens, current tenant, tenant list and theme.
//
// The refresh token is the SSO credential: it is exchanged for an access
// token scoped to one tenant, so switching tenant never asks for a password.

import { reactive, readonly } from 'vue'
import { createApiClient } from '../api/client.js'
import { APPEARANCES, applyTheme, resolveTheme } from '../theme/applyTheme.js'

const STORAGE_KEY = 'tenantkit.session'

function load() {
  try {
    return JSON.parse(localStorage.getItem(STORAGE_KEY)) ?? {}
  } catch {
    return {}
  }
}

const saved = load()

// Light or dark is a choice of this device, not of the account: kept apart from
// the session, so it survives signing out.
const APPEARANCE_KEY = 'tenantkit.appearance'

function loadAppearance() {
  try {
    const value = localStorage.getItem(APPEARANCE_KEY)
    return APPEARANCES.includes(value) ? value : 'system'
  } catch {
    return 'system'
  }
}

const darkQuery =
  typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-color-scheme: dark)')
    : null

const state = reactive({
  access: saved.access ?? null,
  refresh: saved.refresh ?? null,
  tenant: saved.tenant ?? null,
  tenants: saved.tenants ?? [],
  user: saved.user ?? null,
  theme: resolveTheme(),
  themeTenantName: null,
  // Tenant named by the page's own subdomain (acme.example.com), if any.
  hostTenant: null,
  appearance: loadAppearance(),
  unread: 0,
  // A message for the whole page, whatever it shows (App.vue): set when an action
  // was not done because the tenant changed under it.
  flash: '',
  // Whether ``flash`` reports a failure: a later success must not replace it.
  flashFailed: false,
  // One-time secrets (key, signing secret, invite link) that came back after the
  // user switched away from their tenant: shown app-wide (App.vue), since the page
  // that asked may be gone. Each is shown only once, so none replaces another.
  // [{ id, what, value, tenantName }]
  keepsakes: [],
  // Goes up when the session ends or another person's is taken up (see sessionId).
  sessionId: 0,
  // Goes up only when another person's session is taken up: pages start afresh
  // then (App.vue). A sign-out goes to the login page anyway.
  personKey: 0,
  // Goes up when this tab moves to another tenant by the user's switch here, or by
  // taking up another tab's session; views read it to tell a switch from other
  // moves. Moves this tab makes on its own (signed out, removed) don't count.
  switches: 0,
  // The Branding editor shows the theme exactly as saved (light), whatever the
  // appearance: it edits the colours that dark mode would replace.
  editingTheme: false,
})

/** Whether the page is drawn dark now: the person's choice, or else the system's. */
export function isDarkNow() {
  if (state.appearance === 'system') return Boolean(darkQuery?.matches)
  return state.appearance === 'dark'
}

/** Draw the current tenant theme in the current appearance. */
function repaint() {
  applyTheme(state.theme, document.documentElement, {
    dark: isDarkNow() && !state.editingTheme,
  })
}

/** On while the Branding editor is open: draw the theme as saved, not darkened. */
export function setEditingTheme(on) {
  state.editingTheme = Boolean(on)
  repaint()
}

/** 'system', 'light' or 'dark', remembered on this device. */
export function setAppearance(value) {
  if (!APPEARANCES.includes(value)) throw new Error(`Unknown appearance: ${value}`)
  state.appearance = value
  try {
    localStorage.setItem(APPEARANCE_KEY, value)
  } catch {
    // Unavailable storage: the choice lasts this page load.
  }
  repaint()
}

// Following the system: repaint when it switches (at sunset, say).
darkQuery?.addEventListener?.('change', () => {
  if (state.appearance === 'system') repaint()
})

// Draw the chosen appearance at once, before any request: the tenant's colours
// arrive with its theme, but a dark pick on a light system must not flash white.
if (typeof document !== 'undefined') repaint()

function persist() {
  try {
    if (state.refresh) {
      const { access, refresh, tenant, tenants, user } = state
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ access, refresh, tenant, tenants, user }))
    } else {
      localStorage.removeItem(STORAGE_KEY)
    }
  } catch {
    // Storage can be unavailable (private mode); the session then lasts one page load.
  }
}

// For account-level calls: no tenant is named, so a tenant switch while one is
// out neither refuses it nor reports it as "done in" a tenant.
const ACCOUNT = { tenant: false }

export const api = createApiClient({
  getAccessToken: () => state.access,
  getTenant: () => state.tenant,
  getSessionId: () => state.sessionId,
  onUnauthorized: ({ pinned } = {}) => refreshAccess(state.tenant, { pinned }),
  // The page that sent it shows another tenant now (and drops its outcome), so the
  // whole app says how it went.
  onSettledElsewhere: ({ tenant, error }) => {
    if (!state.refresh) return // Signed out meanwhile: nothing to tell.
    const name = state.tenants.find((t) => t.slug === tenant)?.name ?? tenant
    if (error) sayFailed(`In ${name}, after this page moved away from it: ${error.message}`)
    else if (!state.flashFailed)
      state.flash = `Done in ${name}, after this page moved away from it.`
  },
  onError: (error, { tenant, method } = {}) => {
    if (error.data?.code === 'tenant_changed') {
      if (state.refresh) sayFailed(error.message)
      return undefined
    }
    // Moving out of the tenant: the page that sent this shows another one by the
    // time it hears back, and drops the error, so say here that a change failed.
    const leave = () => {
      // Only for a change that named this tenant: a refused token refresh (which
      // names none) is reported by the change that needed it (see the API client).
      if (method && method !== 'GET' && tenant && state.refresh) {
        const name = state.tenants.find((t) => t.slug === state.tenant)?.name ?? state.tenant
        sayFailed(`Not done in ${name}: ${error.message}`)
      }
      return leaveBlockedTenant()
    }
    if (isTwoFactorRefusal(error) && error.data.tenant === state.tenant) return leave()
    // The current tenant was closed (or suspended) meanwhile: every request names
    // it and fails, so move to another one, or to none. Only if the request was for
    // the tenant the session is in now: a late answer for one already left says
    // nothing about this one.
    if (isGoneTenant(error) && (tenant === undefined || tenant === state.tenant)) {
      return leave()
    }
    return undefined
  },
})

function isGoneTenant(error) {
  return error?.status === 404 && error.data?.code === 'unknown_tenant' && Boolean(state.tenant)
}

/** The tenant asks every member for two-factor sign-in, and this user hasn't turned it on. */
function isTwoFactorRefusal(error) {
  return error?.status === 403 && error.data?.code === 'two_factor_required'
}

/**
 * The current tenant started asking for two-factor sign-in: carry on without a
 * tenant (or in another one that doesn't ask) so the Account page still works.
 */
let leaving = null
async function leaveBlockedTenant() {
  // Several requests can be refused at once: leave once (and never wait on ourselves).
  // A second refusal waits for the leave under way, so its request sees the move
  // (and is reported as cut off by it, see the API client).
  if (leaving) return leaving.then(() => false)
  if (!state.tenant) return false
  leaving = refreshWithoutTenant().finally(() => {
    leaving = null
  })
  return leaving
}

/** New access token for whichever tenant the server picks (the first one open), or none. */
async function refreshWithoutTenant(tries = 3) {
  if (!state.refresh) return false
  const { tenant, sessionId, refresh } = state
  // Only the token changed (another tab of this person signed in again): still in
  // the tenant to move out of, so ask again with the new token (a few times at most).
  const renewed = () =>
    tries > 1 &&
    state.tenant === tenant &&
    state.sessionId === sessionId &&
    state.refresh !== refresh
  try {
    const data = await api.post(
      '/auth/refresh/',
      { refresh: state.refresh },
      { auth: false, tenant: false, retry: false },
    )
    if (renewed()) return refreshWithoutTenant(tries - 1)
    // Moved meanwhile (a switch, say), or another person's session taken up:
    // applying this would undo that.
    if (state.tenant !== tenant || state.sessionId !== sessionId) return false
    applyRefreshed(data, refresh)
    // Not awaited: a leave under way (leaveBlockedTenant) wraps this, and the
    // theme request's own refusal would wait on that leave, and so on itself.
    void loadTheme()
    return true
  } catch (error) {
    if (renewed()) return refreshWithoutTenant(tries - 1)
    // This session's refresh token is dead (revoked by a password change, say),
    // though its access token may still work a while: as refreshAccess does, take
    // up another tab's newer session, or sign out, rather than stay stuck in the
    // tenant it couldn't leave.
    if (error?.status === 401 && state.refresh === refresh && state.sessionId === sessionId) {
      if (!adoptStored()) clearSession()
      // The same person signed in again, still in the tenant to leave: ask again.
      // (A session taken up in another tenant stays there.)
      else if (renewed()) return refreshWithoutTenant(tries - 1)
    }
    return false
  }
}

/**
 * Apply an answer to a refresh sent with ``sent``. When a newer refresh token was
 * taken up meanwhile (the same person signed in again in another tab), its move
 * (tenant, tenants) still applies, but its tokens belong to the older session:
 * keep the newer one and get an access token from it, for the tenant moved to.
 * Not awaited: this can run inside a leave under way (see leaveBlockedTenant).
 */
function applyRefreshed(data, sent) {
  if (state.refresh === sent) return applySession(data)
  // eslint-disable-next-line no-unused-vars
  const { access: _a, refresh: _r, ...rest } = data
  applySession(rest)
  void refreshAccess(state.tenant)
}

/** Tenants this user can't open until they turn on two-factor sign-in. */
export function tenantsNeedingTwoFactor() {
  if (!state.user || state.user.two_factor) return []
  return state.tenants.filter((t) => t.requires_two_factor)
}

function applySession(data) {
  if (data.access) state.access = data.access
  if (data.refresh) state.refresh = data.refresh
  // A session can have no tenant (a new user who was invited, or who left
  // their last tenant): the payload then says `tenant: null`.
  if ('tenant' in data) state.tenant = data.tenant?.slug ?? null
  if (data.tenants) state.tenants = data.tenants
  if (data.user) state.user = data.user
  persist()
}

export const session = readonly(state)

/** Take the session another tab saved, when it is a newer one (another refresh token). */
function adoptStored() {
  const stored = load()
  if (!stored.refresh || stored.refresh === state.refresh) return false
  const before = state.tenant
  // Another person's session: what this one was shown is not theirs to see.
  if ((stored.user?.id ?? null) !== (state.user?.id ?? null)) {
    clearNotices()
    state.personKey += 1
  }
  Object.assign(state, {
    access: stored.access ?? null,
    refresh: stored.refresh,
    tenant: stored.tenant ?? null,
    tenants: stored.tenants ?? [],
    user: stored.user ?? null,
  })
  // Another tab's session is in another tenant: this tab moved without being
  // asked here, so changes still on their way are reported (see the API client),
  // in words true whatever that tab did. And the page is branded for it.
  if (state.tenant !== before) {
    state.switches += 1
    void loadTheme()
  }
  return true
}

// Tabs share one saved session. When another tab signs in again (a password
// change ends every other session, say), this one carries on with its tokens
// rather than failing with its own, now revoked, ones.
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key !== STORAGE_KEY) return
    if (event.newValue) adoptStored()
    // Signed out in another tab: sign out here too, so this tab can't write the
    // tokens back (any persist() would) and sign the other tab in again.
    else if (state.refresh) clearSession()
  })
}

export function isAuthenticated() {
  return Boolean(state.refresh && state.access)
}

/** True when the session is scoped to a tenant; pages with tenant data need one. */
export function hasTenant() {
  return Boolean(state.tenant)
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
    const current = await api.get('/tenant/current/', { auth: false, tenant: false })
    state.hostTenant = current.tenant
  } catch {
    state.hostTenant = null
  }
  return state.hostTenant
}

// Only the newest loadTheme() may paint: an older answer (for the tenant before a
// switch, say) that arrives late is dropped, and its caller gets the newest one's
// theme instead (the Branding page fills its form from it). A local preview
// (setTheme) counts as newest too.
let latestTheme = 0
let newestLoad = null

export function loadTheme() {
  const load = paintTheme(++latestTheme)
  newestLoad = load
  return load
}

async function paintTheme(ticket) {
  if (!state.hostTenant && !state.tenant) {
    // Main site, nobody signed in: nothing to brand, so don't ask (it would 404).
    state.theme = resolveTheme()
    state.themeTenantName = null
    document.title = 'tenantkit'
    repaint()
    return state.theme
  }
  let theme = null
  try {
    theme = await api.get('/tenant/theme/')
  } catch {
    // No tenant for this request (e.g. plain localhost before login): defaults.
  }
  // Superseded: newestLoad is a later call's (never this one), or null after a preview.
  if (ticket !== latestTheme) return newestLoad ?? state.theme
  state.theme = resolveTheme(theme ?? undefined)
  state.themeTenantName = theme?.tenant_name ?? null
  document.title = theme?.tenant_name ? `${theme.tenant_name} · tenantkit` : 'tenantkit'
  repaint()
  return state.theme
}

/** Add a failure to the page-wide message, keeping any failure already there. */
function sayFailed(text) {
  if (state.flashFailed && state.flash.includes(text)) return // Said already.
  state.flash = state.flashFailed && state.flash ? `${state.flash} ${text}` : text
  state.flashFailed = true
}

export function dismissFlash() {
  state.flash = ''
  state.flashFailed = false
}

let keepsakeIds = 0

/** Show a one-time secret for a tenant the user has left (see ``keepsakes``). */
export function showKeepsake(what, value, tenantName, sessionId) {
  // Signed out meanwhile, or another person signed in: never leave a secret on the
  // login page, or show it to them. ``sessionId`` is ``session.sessionId`` as it
  // was when the request was sent.
  if (!state.refresh || sessionId !== state.sessionId) return
  keepsakeIds += 1
  state.keepsakes.push({ id: keepsakeIds, what, value, tenantName })
}

export function dismissKeepsake(id) {
  state.keepsakes = state.keepsakes.filter((k) => k.id !== id)
}

/** Drop what the page-wide notices show: they belong to the session that ends. */
function clearNotices() {
  state.sessionId += 1
  state.flash = ''
  state.flashFailed = false
  state.keepsakes = []
}

/** Preview or adopt a theme locally (the Branding page uses this while editing). */
export function setTheme(theme) {
  latestTheme += 1 // A load still on its way mustn't paint over the preview.
  newestLoad = null
  state.theme = resolveTheme(theme)
  repaint()
}

/**
 * Create an account and its first tenant; the response signs the user straight in.
 * With `inviteToken` (from an invite link) no tenant is created: the account joins on /join.
 */
export async function signup({ username, email, password, tenantSlug, tenantName, inviteToken }) {
  if (state.hostTenant) {
    // Every later request would send X-Tenant: <new tenant> to a host that names
    // another tenant, and the API rejects that combination.
    throw new Error(`Sign up on the main site, not on ${state.hostTenant}'s address.`)
  }
  const body = inviteToken
    ? { username, email, password, invite_token: inviteToken }
    : { username, email, password, tenant_slug: tenantSlug, tenant_name: tenantName }
  const data = await api.post('/auth/signup/', body, { auth: false, tenant: false })
  applySession(data)
  await loadTheme()
  return data
}

export async function login(username, password, tenant) {
  const body = { username, password }
  const target = state.hostTenant ?? tenant
  if (target) body.tenant = target
  const data = await api.post('/auth/login/', body, { auth: false })
  // Two-factor on: no session yet. The caller asks for a code and calls loginWithCode.
  if (data.two_factor_required) return data
  applySession(data)
  await loadTheme()
  return data
}

/** Second step of a two-factor sign-in: the challenge from login() plus a code. */
export async function loginWithCode(challenge, code) {
  const data = await api.post('/auth/login/2fa/', { challenge, code }, { auth: false })
  applySession(data)
  await loadTheme()
  return data
}

/** Ask for a one-time sign-in link by email. The answer is the same whether or not the account exists. */
export async function requestSignInLink(user) {
  const body = { user }
  if (state.hostTenant) body.tenant = state.hostTenant
  await api.post('/auth/login/link/', body, { auth: false, tenant: false })
}

/** Sign in with the token from an emailed link. Like login(): may ask for a code first. */
export async function loginWithLink(token) {
  const body = { token }
  if (state.hostTenant) body.tenant = state.hostTenant
  const data = await api.post('/auth/login/link/confirm/', body, { auth: false })
  if (data.two_factor_required) return data
  applySession(data)
  await loadTheme()
  return data
}

/** Exchange the refresh token for an access token (optionally for another tenant). */
export async function refreshAccess(tenant = state.tenant, { pinned = true } = {}) {
  if (!state.refresh) return false
  const sent = state.refresh
  const sessionId = state.sessionId
  const userId = state.user?.id
  try {
    const body = { refresh: sent }
    if (tenant) body.tenant = tenant
    // The tenant goes in the body only: a header naming a tenant that was closed
    // meanwhile would be refused before the refresh could move the session on.
    const data = await api.post('/auth/refresh/', body, {
      auth: false,
      retry: false,
      tenant: false,
    })
    // Another person's session was taken up meanwhile: this answer is not theirs.
    if (sessionId !== state.sessionId) return false
    // Switched meanwhile, or another tab's session (same person) was taken up:
    // applying this answer would quietly undo that. The switch brought fresh
    // tokens, so a request that names no tenant can still go again.
    if ((state.tenant ?? null) !== (tenant ?? null)) return !pinned
    if (state.refresh !== sent) return state.user?.id === userId
    applySession(data)
    return true
  } catch (error) {
    if (sessionId !== state.sessionId) return false
    // Switched meanwhile: this failure is about the tenant left; recovering from it
    // (moving out, signing out) would undo the switch.
    if ((state.tenant ?? null) !== (tenant ?? null)) return !pinned
    if (error.status === 401) {
      // Revoked, but another tab may have signed in since: use its session. Retry
      // only when it is the same person in the same tenant; else the request
      // would run as someone else, or in another tenant.
      const before = state.user?.id
      // Another tab's session was taken up while this refresh was out (its storage
      // event came first): the dead token was the old one, so don't sign out, and
      // send the request again if that session is the same person's, in this tenant.
      if (state.refresh !== sent) return state.user?.id === userId && state.tenant === tenant
      if (adoptStored()) {
        const after = state.user?.id
        return before != null && after === before && state.tenant === tenant
      }
      // The refresh token itself is dead (expired or revoked): nothing to revoke.
      clearSession()
    }
    // No longer a member of this tenant (removed from it meanwhile): carry on in
    // another one, or none. The request isn't retried: it was meant for that tenant.
    if (error.status === 403 && tenant && !isTwoFactorRefusal(error)) {
      await refreshWithoutTenant()
    }
    // The tenant now asks for two-factor: onError already moved the session out of
    // it. Not retried either: the request was meant for the tenant just left.
    return false
  }
}

export async function switchTenant(slug, tries = 3) {
  if (slug === state.tenant) return
  if (state.hostTenant && slug !== state.hostTenant) {
    throw new Error(`This page is pinned to '${state.hostTenant}' by its subdomain.`)
  }
  const body = { refresh: state.refresh, tenant: slug }
  const { sessionId, refresh } = state
  const renewed = () =>
    state.refresh && sessionId === state.sessionId && state.refresh !== refresh && tries > 1
  let data
  try {
    // Throws (403) if the user is not a member: the current session stays untouched.
    data = await api.post('/auth/refresh/', body, { auth: false, retry: false, tenant: false })
  } catch (error) {
    // Refused for the old token (another tab of this person signed in again).
    if (renewed()) return switchTenant(slug, tries - 1)
    throw error
  }
  // Only the token changed (this person signed in again in another tab): ask again
  // with it, a few times at most.
  if (renewed()) return switchTenant(slug, tries - 1)
  // Signed out meanwhile (another tab, say), or another person signed in: applying
  // this would sign back in, or write over their session.
  if (!state.refresh || sessionId !== state.sessionId || state.refresh !== refresh) {
    throw new Error('The session changed while switching, so this page did not switch.')
  }
  applySession(data)
  state.switches += 1
  await loadTheme()
}

export async function loadTenants() {
  const { sessionId } = state
  const tenants = await api.get('/tenants/')
  // Signed out (or another person's session taken up) meanwhile: not theirs.
  if (state.sessionId !== sessionId) return state.tenants
  state.tenants = tenants
  persist()
  return state.tenants
}

export async function createTenant(slug, name) {
  const membership = await api.post('/tenants/', { slug, name })
  await loadTenants()
  await enterIfTenantless(membership.slug)
  return membership
}

/** Accept an invitation; a session with no tenant yet moves straight into it. */
export async function acceptInvitation(invitation) {
  await api.post(`/me/invitations/${invitation.id}/accept/`, undefined, ACCOUNT)
  await loadTenants()
  try {
    return await enterIfTenantless(invitation.tenant)
  } catch (error) {
    // Joined, but the tenant asks for two-factor first: stay out of it for now.
    if (isTwoFactorRefusal(error)) return false
    throw error
  }
}

/** Returns true when the session moved into `slug`. */
async function enterIfTenantless(slug) {
  if (state.tenant) return false
  // On another tenant's subdomain the switch can only be refused: stay out.
  if (state.hostTenant && slug !== state.hostTenant) return false
  await switchTenant(slug)
  return true
}

/**
 * After the user left (or was removed from) the current tenant: move to
 * another tenant they still belong to. With none left the user stays signed
 * in without a tenant, so they can accept an invitation or create one.
 * Returns the new tenant slug, or null when there is none (or the session
 * could not be renewed, in which case it ends).
 */
export async function afterLeavingTenant(tries = 3) {
  if (state.hostTenant) {
    // This page's subdomain belongs to the tenant just left, and no session can
    // continue here: the user's other tenants are on the main site.
    await logout()
    return null
  }
  const { tenant, sessionId, refresh } = state
  // Moved meanwhile (a switch, say), or another person's session taken up.
  const moved = () => state.tenant !== tenant || state.sessionId !== sessionId
  // Only the token changed (this person signed in again in another tab): still in
  // the tenant just left, so ask again with the new token (a few times at most).
  const renewed = () =>
    tries > 1 &&
    state.tenant === tenant &&
    state.sessionId === sessionId &&
    state.refresh !== refresh
  try {
    // No tenant in the body or header: the server picks the oldest membership.
    const data = await api.post(
      '/auth/refresh/',
      { refresh: state.refresh },
      { auth: false, tenant: false, retry: false },
    )
    if (renewed()) return afterLeavingTenant(tries - 1)
    if (moved()) return state.tenant // Stay there.
    applyRefreshed(data, refresh)
    await loadTheme()
    return state.tenant
  } catch (error) {
    if (renewed()) return afterLeavingTenant(tries - 1)
    if (moved()) return state.tenant
    // Refused for an older token, tries used up: the newer session stays, moved
    // out of the tenant left with its own token.
    if (state.refresh !== refresh) {
      await refreshWithoutTenant()
      // Moved out, or another person's session taken up meanwhile (theirs stays).
      if (moved()) return state.tenant
    } else if (error?.status === 401) {
      // This session's own token is dead: nothing can continue.
      await logout()
      return null
    }
    // Couldn't move out now (offline, a server error, or a newer session that
    // must not be revoked): keep the session but name no tenant, rather than the
    // one just left. The next request's answer moves it on.
    state.tenant = null
    persist()
    return null
  }
}

function clearSession() {
  state.access = null
  state.refresh = null
  state.tenant = null
  state.tenants = []
  state.user = null
  state.unread = 0
  clearNotices()
  persist()
  // Back to the default theme, still light or dark as chosen; on a tenant's
  // subdomain, back to that tenant's (its login page is still branded).
  void loadTheme()
}

/**
 * Sign out. The refresh token is revoked on the server first (best effort:
 * the local session ends even when the server can't be reached).
 * `everywhere: true` also signs out every other device.
 */
export async function logout({ everywhere = false } = {}) {
  const refresh = state.refresh
  clearSession()
  if (!refresh) return
  try {
    await api.post('/auth/logout/', { refresh, everywhere }, { auth: false, tenant: false })
  } catch {
    // Offline or server error: the token still expires on its own.
  }
}

// --- Email verification and password reset ----------------------------------

/** Ask for a reset link. The server answers the same whether or not the account exists. */
export async function requestPasswordReset(user) {
  await api.post('/auth/password-reset/', { user }, { auth: false, tenant: false })
}

/**
 * Set a new password from a reset link. The server signs the user out on
 * every device, so any session in this browser ends too.
 */
export async function resetPassword({ uid, token, password }) {
  await api.post(
    '/auth/password-reset/confirm/',
    { uid, token, password },
    { auth: false, tenant: false },
  )
  if (state.refresh) clearSession()
}

/** Confirm an email address from its link; refreshes the session's flag if signed in. */
/** Turn off one kind of optional mail from the link in it; returns the kind. */
export async function unsubscribe(token) {
  const { kind } = await api.post('/auth/unsubscribe/', { token }, { auth: false, tenant: false })
  return kind
}

export async function verifyEmail(token) {
  await api.post('/auth/verify-email/', { token }, { auth: false, tenant: false })
  if (state.refresh) await refreshAccess()
}

/**
 * Send the confirmation link again. Returns true if a mail went out; false if
 * there was nothing to confirm (then the session's flag is brought up to date).
 */
export async function resendVerification() {
  const { sent, email_verified: verified } = await api.post(
    '/auth/verify-email/resend/',
    undefined,
    { tenant: false },
  )
  if (!sent && state.user) {
    state.user = { ...state.user, email_verified: verified }
    persist()
  }
  return sent
}

// --- My account ------------------------------------------------------------------

/** Change the password. Other devices are signed out; this one gets new tokens. */
/** `code`: from the authenticator app, needed when two-factor is on. */
export async function changePassword(currentPassword, newPassword, code = '') {
  const body = { current_password: currentPassword, new_password: newPassword }
  if (code) body.code = code
  const tenant = state.tenant
  const sessionId = state.sessionId
  await applyFor(tenant, sessionId, await api.post('/auth/password/', body, ACCOUNT))
}

/**
 * A new session from an action sent in ``tenant`` (it ends the others). Switched
 * meanwhile: keep the tenant switched to, with the new refresh token, rather than
 * quietly moving back.
 */
async function applyFor(tenant, sessionId, data) {
  // Signed out meanwhile, or another person signed in: don't sign back in, or
  // write this session over theirs.
  if (!state.refresh || sessionId !== state.sessionId) return
  if ((state.tenant ?? null) === (tenant ?? null)) return applySession(data)
  // eslint-disable-next-line no-unused-vars
  const { access, tenant: _left, ...rest } = data
  applySession(rest)
  // Moved to no tenant meanwhile (removed, or a tenant now asking for two-factor):
  // renew the way that move was made, which keeps the server's rules for it.
  if (state.tenant) await refreshAccess(state.tenant)
  else await refreshWithoutTenant()
}

/** Ask to move the account to `email`; it changes once that address confirms. */
export async function requestEmailChange(email, password, code) {
  await api.post('/auth/email/', { email, password, ...(code ? { code } : {}) }, ACCOUNT)
}

/** Confirm the new address from its link; refreshes the session if signed in here. */
export async function confirmEmailChange(token) {
  await api.post('/auth/email/confirm/', { token }, { auth: false, tenant: false })
  if (state.refresh) await refreshAccess()
}

// --- Closing tenants and deleting the account --------------------------------------

/** Close the current tenant (owners). Moves the session to another tenant, if any. */
/** `code`: from the authenticator app, needed when two-factor is on. */
export async function closeTenant(slug, password, code = '') {
  const body = { slug, password, ...(code ? { code } : {}) }
  // On the tenant's own subdomain nothing can be sent once it is closed (the
  // address stops resolving), so the close itself revokes this device's session.
  if (state.hostTenant) body.refresh = state.refresh
  const sessionId = state.sessionId
  await api.post('/tenant/close/', body)
  // Another person signed in here meanwhile: nothing here is about them.
  if (sessionId !== state.sessionId) return state.tenant
  if (!state.hostTenant && state.tenant !== slug) {
    // Moved on meanwhile (a switch, say): stay there, just drop the closed tenant.
    if (state.refresh) await loadTenants()
    return state.tenant
  }
  if (state.hostTenant) {
    // No session can continue here. The user's other tenants are on the main site.
    clearSession()
    return null
  }
  return afterLeavingTenant()
}

/** Delete the account. Returns the slugs of tenants closed with it. */
export async function deleteAccount(password, code) {
  const body = { password, ...(code ? { code } : {}) }
  const userId = state.user?.id
  const { closed_tenants: closed } = await api.post('/auth/account/delete/', body, ACCOUNT)
  // Another person signed in here meanwhile: their session stays, and the page
  // that asked is told (null) not to move on. Signed out, or this same person
  // signed in again (with tokens of the deleted account): still done.
  if (state.refresh && state.user?.id !== userId) return null
  clearSession()
  return closed
}

// --- Data export --------------------------------------------------------------------

/** Everything the current tenant holds (owners). */
export function exportTenant() {
  return api.get('/tenant/export/')
}

/** Everything the app holds about the signed-in user. */
export function exportAccount() {
  return api.get('/auth/account/export/', ACCOUNT)
}

// --- Two-factor sign-in --------------------------------------------------------------

export function twoFactorStatus() {
  return api.get('/auth/2fa/', ACCOUNT)
}

/** Returns {secret, otpauth_uri} to put into an authenticator app. */
/**
 * The secret a request sent for user ``userId`` got back: refused only when another
 * person is signed in here now. Signed out, or this same person signed in again,
 * it is still theirs, and it can't be had again (the server already acted).
 */
function onlyFor(userId, value) {
  // Said in words about no account: whoever reads it is someone else. (Their
  // page starts afresh anyway: App.vue.)
  if (state.refresh && state.user?.id !== userId) {
    throw new Error('The session here changed while this was being sent.')
  }
  return value
}

export async function beginTwoFactor(password) {
  const userId = state.user?.id
  const setup = await api.post('/auth/2fa/setup/', { password }, ACCOUNT)
  return onlyFor(userId, setup)
}

/** Turns two-factor on. Other devices are signed out; this one gets a new session.
 * Returns the recovery codes, which are shown only now. */
export async function confirmTwoFactor(code) {
  const tenant = state.tenant
  const sessionId = state.sessionId
  const userId = state.user?.id
  const { recovery_codes: codes, ...data } = await api.post('/auth/2fa/confirm/', { code }, ACCOUNT)
  await applyFor(tenant, sessionId, data)
  // Another person's tab by now: never show them these codes.
  onlyFor(userId, null)
  if (!state.tenant && state.tenants.some((t) => t.requires_two_factor)) {
    // A tenant was waiting for this: go in now (the server picks the first one open).
    await refreshWithoutTenant()
  }
  return codes
}

export async function disableTwoFactor(password, code) {
  const userId = state.user?.id
  await api.post('/auth/2fa/disable/', { password, code }, ACCOUNT)
  // Only for the account it was sent for (it may have signed in again meanwhile).
  if (state.user && state.user.id === userId) {
    state.user = { ...state.user, two_factor: false }
    persist()
  }
}

export async function newRecoveryCodes(password, code) {
  const userId = state.user?.id
  const { recovery_codes: codes } = await api.post(
    '/auth/2fa/recovery-codes/',
    { password, code },
    ACCOUNT,
  )
  return onlyFor(userId, codes)
}

// --- Sessions (devices) -------------------------------------------------------------

// --- In-app notifications -----------------------------------------------------

/** How many unread notifications there are (kept in `session.unread`). */
export async function refreshUnread() {
  if (!state.refresh) return 0
  const { sessionId } = state
  try {
    const { unread } = await api.get('/me/notifications/unread/', { tenant: false })
    if (state.sessionId === sessionId) state.unread = unread
  } catch {
    // A badge that can't update keeps its last value.
  }
  return state.unread
}

/** A page of notifications, newest first; pass the cursor of the page before for more. */
export function listNotifications(cursor = null, { unread = false } = {}) {
  const params = new URLSearchParams()
  if (cursor) params.set('cursor', cursor)
  if (unread) params.set('unread', 'true')
  // Not params.size: Safari before 17 and Chrome before 113 don't have it.
  const query = params.toString() ? `?${params}` : ''
  return api.get(`/me/notifications/${query}`, { tenant: false })
}

/** Mark these notifications read (all of them without ids). */
export async function markNotificationsRead(ids) {
  const body = ids ? { ids } : {}
  const { sessionId } = state
  const { unread } = await api.post('/me/notifications/read/', body, { tenant: false })
  if (state.sessionId === sessionId) state.unread = unread
  return unread
}

/** Which optional mails this user gets: `{mentions}`. */
export function getMailPreferences() {
  return api.get('/auth/preferences/', { tenant: false })
}

export function setMailPreferences(changes) {
  return api.patch('/auth/preferences/', changes, { tenant: false })
}

export function listSessions() {
  return api.get('/auth/sessions/', ACCOUNT)
}

/** Signing a device out needs the password: a leaked access token alone can't. */
export function endSession(id, password) {
  return api.request('DELETE', `/auth/sessions/${id}/`, { password }, ACCOUNT)
}

/** Signs out every other device; returns how many were ended. */
export async function endOtherSessions(password) {
  return (await api.post('/auth/sessions/end-others/', { password }, ACCOUNT)).ended
}

// --- API keys (current tenant) ------------------------------------------------------

export function listApiKeys() {
  return api.get('/api-keys/')
}

/** Returns the new key's row, with `key` set: the only time it is shown. */
export function createApiKey({ name, readOnly, expiresInDays }) {
  return api.post('/api-keys/', {
    name,
    read_only: readOnly,
    expires_in_days: expiresInDays || null,
  })
}

/** Only the name changes; the key itself keeps working. Your own keys only. */
export function renameApiKey(id, name) {
  return api.patch(`/api-keys/${id}/`, { name })
}

export function revokeApiKey(id) {
  return api.delete(`/api-keys/${id}/`)
}

// --- Webhooks (owners and admins) -------------------------------------------

export function listWebhooks() {
  return api.get('/webhooks/')
}

/** The event types an endpoint can ask for: `[{ value, label }]`. */
export function listWebhookEvents() {
  return api.get('/webhooks/events/')
}

/** Returns the new endpoint, with `secret` set: the only time it is shown. */
export function createWebhook({ url, description, events }) {
  return api.post('/webhooks/', { url, description, events })
}

export function updateWebhook(id, changes) {
  return api.patch(`/webhooks/${id}/`, changes)
}

export function deleteWebhook(id) {
  return api.delete(`/webhooks/${id}/`)
}

/** Returns `{ secret }`. The old one stops working at once. */
export function rotateWebhookSecret(id) {
  return api.post(`/webhooks/${id}/rotate-secret/`)
}

export function pingWebhook(id) {
  return api.post(`/webhooks/${id}/ping/`)
}

/**
 * One page of deliveries, newest first: `{ next, previous, results }`. Pages follow
 * a cursor, so new deliveries never shift them; pass `cursorOf(next)` (util/cursor.js).
 */
export function listWebhookDeliveries(id, cursor = null) {
  const query = cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''
  return api.get(`/webhooks/${id}/deliveries/${query}`)
}

export function redeliverWebhook(id, deliveryId) {
  return api.post(`/webhooks/${id}/deliveries/${deliveryId}/redeliver/`)
}

// --- Plan --------------------------------------------------------------------

/** `{ plan, label, usage: { members|projects|webhooks: { used, limit } } }`; limit null = unlimited. */
export function getPlan() {
  return api.get('/tenant/plan/')
}

// --- Invite links -----------------------------------------------------------

export function listInviteLinks() {
  return api.get('/invite-links/')
}

/** Returns the new link with `url` set: the only time it is shown. */
export function createInviteLink({ role, expiresInDays, maxUses, allowedDomain }) {
  return api.post('/invite-links/', {
    role,
    expires_in_days: expiresInDays,
    max_uses: maxUses || null,
    allowed_domain: allowedDomain || '',
  })
}

export function revokeInviteLink(id) {
  return api.delete(`/invite-links/${id}/`)
}

/** `{ tenant, tenant_name, role, allowed_domain }`; needs no sign-in. Throws 404 when unusable. */
export function previewInviteLink(token) {
  return api.get(`/join/${encodeURIComponent(token)}/`, { auth: false, tenant: false })
}

/** Join through a link, then move into that tenant. Returns its slug. */
export async function joinWithLink(token) {
  const membership = await api.post(`/join/${encodeURIComponent(token)}/`, undefined, {
    tenant: false,
  })
  await loadTenants()
  // Joined either way; moving into it can still be refused.
  if (state.hostTenant && membership.slug !== state.hostTenant) {
    return { slug: membership.slug, entered: false, reason: 'pinned' }
  }
  try {
    await switchTenant(membership.slug)
  } catch (error) {
    if (isTwoFactorRefusal(error)) {
      return { slug: membership.slug, entered: false, reason: 'two_factor' }
    }
    throw error
  }
  return { slug: membership.slug, entered: true }
}
