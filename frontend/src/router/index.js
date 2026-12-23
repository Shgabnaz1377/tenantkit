import { createRouter, createWebHistory } from 'vue-router'
import { hasTenant, isAuthenticated } from '../auth/session.js'
import LoginView from '../views/LoginView.vue'
import ProjectsView from '../views/ProjectsView.vue'
import TenantsView from '../views/TenantsView.vue'
import BrandingView from '../views/BrandingView.vue'
import MembersView from '../views/MembersView.vue'
import ActivityView from '../views/ActivityView.vue'
import SignupView from '../views/SignupView.vue'

const routes = [
  { path: '/', redirect: { name: 'projects' } },
  { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
  { path: '/signup', name: 'signup', component: SignupView, meta: { public: true } },
  { path: '/projects', name: 'projects', component: ProjectsView, meta: { tenant: true } },
  { path: '/members', name: 'members', component: MembersView, meta: { tenant: true } },
  { path: '/activity', name: 'activity', component: ActivityView, meta: { tenant: true } },
  { path: '/tenants', name: 'tenants', component: TenantsView },
  { path: '/branding', name: 'branding', component: BrandingView, meta: { tenant: true } },
  { path: '/:pathMatch(.*)*', redirect: { name: 'projects' } },
]

export const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (!to.meta.public && !isAuthenticated()) {
    return { name: 'login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (to.meta.public && isAuthenticated()) return { name: 'projects' }
  // Signed in but in no tenant yet: the Tenants page is where to join or create one.
  if (to.meta.tenant && !hasTenant()) return { name: 'tenants' }
  return true
})
