import { createRouter, createWebHistory } from 'vue-router'
import { auth, refresh, needLogin, isAdmin } from './auth.js'

const routes = [
  { path: '/', redirect: '/dashboard' },
  {
    path: '/login',
    name: 'login',
    component: () => import('./views/LoginView.vue'),
    meta: { title: '登录', public: true }
  },
  {
    path: '/invite',
    name: 'invite',
    component: () => import('./views/InviteView.vue'),
    meta: { title: '邀请加入', public: true }
  },
  {
    path: '/dashboard',
    name: 'dashboard',
    component: () => import('./views/DashboardView.vue'),
    meta: { title: '健康仪表盘', icon: 'DataAnalysis' }
  },
  {
    path: '/chat',
    name: 'chat',
    component: () => import('./views/ChatView.vue'),
    meta: { title: '问库对话', icon: 'ChatDotRound' }
  },
  {
    path: '/memories',
    name: 'memories',
    component: () => import('./views/MemoriesView.vue'),
    meta: { title: '记忆库', icon: 'Collection' }
  },
  {
    path: '/audit',
    name: 'audit',
    component: () => import('./views/AuditView.vue'),
    meta: { title: '审计日志', icon: 'Clock' }
  },
  {
    path: '/users',
    name: 'users',
    component: () => import('./views/UsersView.vue'),
    meta: { title: '用户管理', icon: 'UserFilled', adminOnly: true }
  },
  {
    path: '/reports',
    name: 'reports',
    component: () => import('./views/ReportListView.vue'),
    meta: { title: '报告历史', icon: 'Document' }
  },
  {
    path: '/reports/:filename',
    name: 'report-detail',
    component: () => import('./views/ReportDetailView.vue'),
    meta: { title: '报告详情', icon: 'Reading' }
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('./views/SettingsView.vue'),
    meta: { title: '设置', icon: 'Setting', adminOnly: true }
  },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' }
]

const router = createRouter({
  history: createWebHistory('/webui/'),
  routes
})

// 全局守卫: 首次进入先拉 /api/me, 未登录一律跳登录页
router.beforeEach(async (to) => {
  if (!auth.ready) {
    await refresh()
  }
  if (to.meta.public) {
    // 已登录还去登录页 → 回首页; 邀请页允许已登录用户查看 (分享链接场景)
    if (to.path === '/login') {
      return auth.authenticated ? { path: '/dashboard' } : true
    }
    return true
  }
  if (needLogin()) {
    return {
      path: '/login',
      query: { redirect: to.fullPath.startsWith('/webui') ? to.fullPath : `/webui${to.fullPath}` }
    }
  }
  if (to.meta.adminOnly && !isAdmin()) {
    return { path: '/dashboard' }
  }
  return true
})

export default router
