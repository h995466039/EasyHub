import { createApp } from 'vue'
import './style.css'
import App from './App.vue'
import { apiMode } from './api/config'
import { restoreApi } from './store'

if (apiMode) await restoreApi()

createApp(App).mount('#app')
