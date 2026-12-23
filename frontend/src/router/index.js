import { createRouter, createWebHistory } from 'vue-router'
import { hasTenant, isAuthenticated } from '../auth/session.js'
import LoginView from '../views/LoginView.vue'
import ProjectsView from '../views/ProjectsView.vue'
import TenantsView from '../views/TenantsView.vue'
import BrandingView from '../views/BrandingView.vue'
import MembersView from '../views/MembersView.vue'
import ActivityView from '../views/ActivityView.vue'
import SignupView from '../views/SignupView.vue'
import ForgotPasswordView from '../views/ForgotPasswordView.vue'
import ResetPasswordView from '../views/ResetPasswordView.vue'
import VerifyEmailView from '../views/VerifyEmailView.vue'
import AccountView from '../views/AccountView.vue'
import ConfirmEmailChangeView from '../views/ConfirmEmailChangeView.vue'
import ApiKeysView from '../views/ApiKeysView.vue'
import WebhooksView from '../views/WebhooksView.vue'
import PlanView from '../views/PlanView.vue'
import JoinView from '../views/JoinView.vue'
import NotificationsView from '../views/NotificationsView.vue'
import UnsubscribeView from '../views/UnsubscribeView.vue'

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
