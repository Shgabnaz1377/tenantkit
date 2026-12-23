import { createRouter, createWebHistory } from 'vue-router'
import { isAuthenticated } from '../auth/session.js'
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
  { path: '/projects', name: 'projects', component: ProjectsView },
  { path: '/members', name: 'members', component: MembersView },
  { path: '/activity', name: 'activity', component: ActivityView },
  { path: '/tenants', name: 'tenants', component: TenantsView },
  { path: '/branding', name: 'branding', component: BrandingView },
  { path: '/:pathMatch(.*)*', redirect: { name: 'projects' } },
]

export const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (!to.meta.public && !isAuthenticated()) {
    return { name: 'login', query: to.fullPath !== '/' ? { next: to.fullPath } : {} }
  }
  if (to.meta.public && isAuthenticated()) return { name: 'projects' }
  return true
})
