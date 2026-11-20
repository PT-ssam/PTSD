import { createApp } from 'vue'
import 'pretendard/dist/web/static/pretendard.css'
import './styles/base.css'
import './styles/app.css'
import './styles/dark.css'
import './styles/sheet.css' // 시트형(엑셀 느낌) 화면 스타일
import App from './App.vue'
import router from './router'
import { applyTheme } from './lib/store'

applyTheme()
createApp(App).use(router).mount('#app')
