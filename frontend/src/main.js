import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router/index.js'
import { detectHostTenant, loadTheme } from './auth/session.js'
import './styles.css'

// Brand the page as early as possible: on a tenant subdomain this themes the
// login screen too, before anyone has signed in.
detectHostTenant().then(loadTheme)

createApp(App).use(router).mount('#app')
