import { createRouter, createWebHistory } from 'vue-router'
import { hasTenant, isAuthenticated } from '../auth/session.js'
// Sign-in and Projects (where most visits land) are in the first download; every
// other page is its own chunk, fetched the first time it's opened.
import LoginView from '../views/LoginView.vue'
import ProjectsView from '../views/ProjectsView.vue'
const TenantsView = () => import('../views/TenantsView.vue')
const BrandingView = () => import('../views/BrandingView.vue')
const MembersView = () => import('../views/MembersView.vue')
const ActivityView = () => import('../views/ActivityView.vue')
const SignupView = () => import('../views/SignupView.vue')
const ForgotPasswordView = () => import('../views/ForgotPasswordView.vue')
const ResetPasswordView = () => import('../views/ResetPasswordView.vue')
const VerifyEmailView = () => import('../views/VerifyEmailView.vue')
const AccountView = () => import('../views/AccountView.vue')
const ConfirmEmailChangeView = () => import('../views/ConfirmEmailChangeView.vue')
const ApiKeysView = () => import('../views/ApiKeysView.vue')
const WebhooksView = () => import('../views/WebhooksView.vue')
const PlanView = () => import('../views/PlanView.vue')
const JoinView = () => import('../views/JoinView.vue')
const NotificationsView = () => import('../views/NotificationsView.vue')
const UnsubscribeView = () => import('../views/UnsubscribeView.vue')

const routes = [
  { path: '/', redirect: { name: 'projects' } },
  { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
  { path: '/signup', name: 'signup', component: SignupView, meta: { public: true } },
  {
    path: '/forgot-password',
    name: 'forgot-password',
    component: ForgotPasswordView,
    meta: { public: true },
  },
  // Links from emails: they work whether or not someone is signed in here.
  {
    path: '/reset-password',
    name: 'reset-password',
    component: ResetPasswordView,
    meta: { open: true },
  },
  { path: '/verify-email', name: 'verify-email', component: VerifyEmailView, meta: { open: true } },
  {
    path: '/confirm-email-change',
    name: 'confirm-email-change',
    component: ConfirmEmailChangeView,
    meta: { open: true },
  },
  { path: '/account', name: 'account', component: AccountView },
  { path: '/notifications', name: 'notifications', component: NotificationsView },
  { path: '/projects', name: 'projects', component: ProjectsView, meta: { tenant: true } },
  { path: '/members', name: 'members', component: MembersView, meta: { tenant: true } },
  { path: '/activity', name: 'activity', component: ActivityView, meta: { tenant: true } },
  { path: '/tenants', name: 'tenants', component: TenantsView },
  { path: '/branding', name: 'branding', component: BrandingView, meta: { tenant: true } },
  { path: '/api-keys', name: 'api-keys', component: ApiKeysView, meta: { tenant: true } },
  { path: '/webhooks', name: 'webhooks', component: WebhooksView, meta: { tenant: true } },
  { path: '/plan', name: 'plan', component: PlanView, meta: { tenant: true } },
  // An invite link: shows where it leads whether or not someone is signed in.
  { path: '/join', name: 'join', component: JoinView, meta: { open: true } },
  {
    path: '/unsubscribe',
    name: 'unsubscribe',
    component: UnsubscribeView,
    meta: { open: true },
  },
  { path: '/:pathMatch(.*)*', redirect: { name: 'projects' } },
]

export const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (to.meta.open) return true
  if (!to.meta.public && !isAuthenticated()) {
    return { name: 'login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (to.meta.public && isAuthenticated()) return { name: 'projects' }
  // Signed in but in no tenant yet: the Tenants page is where to join or create one.
  if (to.meta.tenant && !hasTenant()) return { name: 'tenants' }
  return true
})

// After a deploy, an open tab may ask for a page chunk the server no longer has.
// Load that page afresh instead (once per path, so a real outage can't loop).
export function reloadOnStaleChunk(error, to) {
  const stale =
    /dynamically imported module|Importing a module script failed|error loading dynamically/i
  if (!stale.test(error?.message ?? '')) return false
  const key = `chunk-reload:${to.fullPath}`
  try {
    if (sessionStorage.getItem(key)) return false
    sessionStorage.setItem(key, '1')
  } catch {
    return false // No storage: no way to tell a first try from a loop.
  }
  window.location.assign(to.fullPath)
  return true
}

router.onError(reloadOnStaleChunk)
// The page loaded: the next deploy may reload it again.
router.afterEach((to, from, failure) => {
  if (failure) return
  try {
    sessionStorage.removeItem(`chunk-reload:${to.fullPath}`)
  } catch {
    // No storage: nothing was kept.
  }
})
