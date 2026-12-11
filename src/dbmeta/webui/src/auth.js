// 登录状态 (全局单例, 供 router 守卫 / App.vue / LoginView 共用)
import { reactive } from 'vue'
import { me, login as apiLogin, logout as apiLogout } from './api.js'

export const auth = reactive({
  ready: false, // 是否已拉取过 /api/me
  authenticated: false,
  username: '',
  role: 'viewer',
  authEnabled: true
})

// 拉取当前登录状态 (刷新页面 / 路由跳转前调)
export async function refresh() {
  try {
    const r = await me()
    auth.authenticated = !!r.authenticated
    auth.username = r.username || ''
    auth.role = r.role || 'viewer'
    auth.authEnabled = r.auth_enabled !== false
  } catch (e) {
    auth.authenticated = false
  } finally {
    auth.ready = true
  }
  return auth.authenticated
}

export async function doLogin(username, password) {
  const r = await apiLogin({ username, password })
  auth.authenticated = true
  auth.username = r.username || username
  auth.role = r.role || 'viewer'
  auth.authEnabled = r.auth_enabled !== false
  auth.ready = true
  return r
}

export async function doLogout() {
  try {
    await apiLogout()
  } catch (e) {
    // 即使请求失败也按已退出处理
  }
  auth.authenticated = false
  auth.username = ''
  auth.role = 'viewer'
}

// 是否需要登录 (认证关闭时永远不需要)
export function needLogin() {
  return auth.authEnabled && !auth.authenticated
}

export function isAdmin() {
  return !auth.authEnabled || auth.role === 'admin'
}

// 是否能发起对话/体检 (admin / editor)
export function canEdit() {
  return !auth.authEnabled || auth.role === 'admin' || auth.role === 'editor'
}
