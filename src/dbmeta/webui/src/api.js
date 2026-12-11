import axios from 'axios'
import { ElMessage } from 'element-plus'

// 登录页路径 (SPA history base 为 /webui/)
export const LOGIN_PATH = '/webui/login'

// baseURL 留空, 走相对路径 (nginx / flask 同源代理)
const api = axios.create({
  baseURL: '/api',
  timeout: 600000,  // 体检可能 5 分钟
  withCredentials: true,  // 带上 session cookie
  headers: { 'Content-Type': 'application/json' }
})

api.interceptors.response.use(
  r => r.data,
  err => {
    const status = err.response?.status
    const msg = err.response?.data?.error || err.message || '请求失败'
    if (status === 401) {
      const here = window.location.pathname + window.location.search
      if (here.startsWith(LOGIN_PATH)) {
        // 已在登录页 → 显示"用户名或密码错误"
        ElMessage.error(msg)
      } else {
        // 未登录 / session 过期 → 跳登录页 (带 redirect 回跳)
        ElMessage.warning(msg)
        window.location.replace(`${LOGIN_PATH}?redirect=${encodeURIComponent(here)}`)
      }
      return Promise.reject(err)
    }
    ElMessage.error(`API: ${msg}`)
    return Promise.reject(err)
  }
)

// === 认证 ===
export const login = (data) => api.post('/login', data)
export const logout = () => api.post('/logout')
export const me = () => api.get('/me')
export const changeMyPassword = (data) => api.post('/me/password', data)
export const resetPasswordWithToken = (data) => api.post('/reset-password', data)
export const registrationInfo = () => api.get('/registration')
export const register = (data) => api.post('/register', data)

// === 邀请码 (admin; 系统随机生成, 不可手填) ===
export const listInviteCodes = () => api.get('/invite-codes')
export const generateInviteCodes = (data) => api.post('/invite-codes', data)
export const updateInviteCode = (code, data) =>
  api.put(`/invite-codes/${encodeURIComponent(code)}`, data)
export const revokeInviteCode = (code) => api.delete(`/invite-codes/${encodeURIComponent(code)}`)

// === 用户管理 (admin) ===
export const listUsers = () => api.get('/users')
export const createUser = (data) => api.post('/users', data)
export const updateUser = (username, data) => api.put(`/users/${encodeURIComponent(username)}`, data)
export const deleteUser = (username) => api.delete(`/users/${encodeURIComponent(username)}`)
export const createResetToken = (username) =>
  api.post(`/users/${encodeURIComponent(username)}/reset-token`)

// === 数据库 ===
// 兼容两种签名: listDatabases('mysql') 旧写法 / listDatabases({ conn }) 连接管理器
export const listDatabases = (opts = {}) => {
  const params = {}
  if (typeof opts === 'string') {
    if (opts) params.db_type = opts
  } else {
    if (opts.dbType) params.db_type = opts.dbType
    if (opts.conn) params.conn = opts.conn
  }
  return api.get('/databases', { params })
}

export const listTables = (database, limit = 50, opts = {}) => {
  const p = typeof opts === 'string' ? { db_type: opts } : opts || {}
  const params = { limit }
  if (p.db_type || p.dbType) params.db_type = p.db_type || p.dbType
  if (p.conn) params.conn = p.conn
  return api.get(`/databases/${database}/tables`, { params })
}

// === 连接管理 (多 MySQL / 多 PostgreSQL) ===
export const listConnections = () => api.get('/connections')
export const saveConnection = (data) => api.post('/connections', data)
export const deleteConnection = (id) => api.delete(`/connections/${id}`)
export const testConnection = (data) => api.post('/connections/test', data)

// === 报告 ===
export const generateReport = (data) => api.post('/report', data)
export const listReports = () => api.get('/reports')
export const getReport = (filename) => api.get(`/reports/${filename}`)

// === 问库对话 (只读 Text-to-SQL, agent 模式) ===
export const askDb = (data) => api.post('/chat', data)
export const startChatTask = (data) => api.post('/chat/start', data)
export const cancelChatTask = (id) => api.post(`/chat/cancel/${id}`)
export const listChatSessions = () => api.get('/chat/sessions')
export const getChatSession = (id) => api.get(`/chat/sessions/${id}`)
export const deleteChatSession = (id) => api.delete(`/chat/sessions/${id}`)

// === 记忆库管理 ===
export const listMemories = (params) => api.get('/memories', { params })
export const deleteMemory = (id) => api.delete(`/memories/${id}`)
export const clearMemories = (connId) => api.post('/memories/clear', { conn_id: connId })

// === 审计日志 ===
export const fetchAudit = (params) => api.get('/audit', { params })

// === LLM 模型列表 (设置页下拉) ===
export const llmModels = (data) => api.post('/llm/models', data)

// === 外部 MCP server 管理 (问库对话挂载扩展工具) ===
export const listMcpServers = () => api.get('/mcp/servers')
export const saveMcpServer = (data) => api.post('/mcp/servers', data)
export const deleteMcpServer = (id) => api.delete(`/mcp/servers/${id}`)
export const testMcpServer = (data) => api.post('/mcp/servers/test', data)

// === 健康检查 ===
export const doctor = () => api.get('/doctor')

// === 设置 ===
export const getSettings = () => api.get('/settings')
export const updateSettings = (data) => api.post('/settings', data)
