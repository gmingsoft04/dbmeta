<template>
  <div style="display: flex; flex-direction: column; height: calc(100vh - 140px)">
    <div class="page-header">
      <div>
        <h2>问库对话</h2>
        <p class="desc">用自然语言查询数据库（只读），AI 生成 SQL 并执行后给出结论；会话自动保存</p>
      </div>
    </div>

    <el-row :gutter="12" style="flex: 1; min-height: 0">
      <!-- 会话列表 -->
      <el-col :span="5">
        <el-card style="height: 100%; overflow-y: auto" body-style="padding: 8px">
          <el-button type="primary" size="small" style="width: 100%" @click="newChat">
            + 新对话
          </el-button>
          <div
            v-for="s in sessions"
            :key="s.id"
            class="session-item"
            :class="{ active: s.id === currentSessionId }"
            @click="selectSession(s.id)"
          >
            <div class="session-title">{{ s.title }}</div>
            <div class="session-time">
              {{ fmtTime(s.updated_at) }}
              <el-icon
                class="session-del"
                @click.stop="removeSession(s.id)"
              ><Delete /></el-icon>
            </div>
          </div>
          <el-empty v-if="!sessions.length" description="暂无会话" :image-size="48" />
        </el-card>
      </el-col>

      <!-- 聊天区 -->
      <el-col :span="19" style="display: flex; flex-direction: column; min-height: 0">
        <el-card style="margin-bottom: 10px">
          <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap">
            <el-select v-model="connId" placeholder="数据库实例" style="width: 220px" @change="onConnChange">
              <el-option v-for="c in connections" :key="c.id" :label="c.name" :value="c.id">
                <span>{{ c.name }}</span>
                <span style="float: right; color: #999; font-size: 12px">
                  {{ c.db_type }} · {{ c.host }}
                </span>
              </el-option>
            </el-select>
            <el-select
              v-model="database"
              placeholder="目标库 (可选)"
              filterable
              clearable
              style="width: 220px"
            >
              <el-option
                v-for="d in databases"
                :key="d.database"
                :label="`${d.database} (${d.tables} 表)`"
                :value="d.database"
              />
            </el-select>
            <span style="color: #999; font-size: 12px">
              只读模式: 仅允许 SELECT / SHOW / EXPLAIN，结果最多返回 50 行
            </span>
          </div>
        </el-card>

        <el-card style="flex: 1; overflow-y: auto" body-style="height: 100%">
          <div ref="msgBox" style="display: flex; flex-direction: column; gap: 14px; min-height: 100%">
            <el-empty v-if="!messages.length" description="问点什么吧，比如: 哪些表 30 天没有更新？" />
            <div
              v-for="(m, i) in messages"
              :key="i"
              :style="{ alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start', maxWidth: '85%' }"
            >
              <div class="bubble" :class="m.role">
                <div style="white-space: pre-wrap">{{ m.content }}</div>
                <div v-if="m.sql || m.trajectory?.length" style="margin-top: 8px">
                  <el-collapse>
                    <el-collapse-item
                      v-if="m.sql"
                      :title="`查看 SQL (${m.rowCount ?? '?'} 行)`"
                      name="sql"
                    >
                      <pre class="sql">{{ m.sql }}</pre>
                    </el-collapse-item>
                    <el-collapse-item
                      v-if="m.trajectory?.length"
                      :title="`Agent 轨迹 (${trajStepCount(m.trajectory)} 步)`"
                      name="traj"
                    >
                      <div v-for="(s, j) in m.trajectory" :key="j" class="traj-step">
                        <div class="traj-head">
                          <span class="traj-badge" :class="s.role">
                            {{ s.role === 'tool' ? '工具' : '思考' }}
                          </span>
                          <span v-if="s.name" class="traj-tool">{{ s.name }}</span>
                          <span class="traj-iter">第 {{ s.iter }} 轮</span>
                        </div>
                        <pre
                          v-if="s.arguments && Object.keys(s.arguments).length"
                          class="traj-pre"
                        >{{ fmtArgs(s.arguments) }}</pre>
                        <div v-if="s.content" class="traj-content">{{ s.content }}</div>
                        <pre v-if="s.result_preview" class="traj-pre">{{ s.result_preview }}</pre>
                      </div>
                    </el-collapse-item>
                  </el-collapse>
                </div>
              </div>
            </div>
        <div v-if="busy" style="align-self: flex-start; color: #909399; display: flex; flex-direction: column; gap: 4px; max-width: 85%">
          <div style="display: flex; gap: 8px; align-items: center">
            <el-icon class="is-loading"><Loading /></el-icon>
            <span>正在思考并执行只读查询…</span>
            <el-button size="small" text type="danger" @click="cancelTask">取消</el-button>
          </div>
          <div v-if="liveProgress" class="live-progress">{{ liveProgress }}</div>
        </div>
          </div>
        </el-card>

        <div style="display: flex; gap: 10px; margin-top: 10px; align-items: flex-end">
          <el-input
            v-model="input"
            type="textarea"
            :rows="2"
            :disabled="busy || !canEdit()"
            :placeholder="canEdit() ? '输入问题, Enter 发送, Shift+Enter 换行' : '只读账号无权发起对话, 请联系管理员升级为 editor/admin'"
            @keydown.enter.exact.prevent="send"
          />
          <el-button type="primary" :loading="busy" :disabled="!canEdit()" @click="send" style="height: 54px">发送</el-button>
        </div>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { ref, computed, nextTick, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Loading, Delete } from '@element-plus/icons-vue'
import {
  listConnections,
  listDatabases,
  startChatTask,
  cancelChatTask,
  listChatSessions,
  getChatSession,
  deleteChatSession
} from '../api.js'
import { canEdit } from '../auth.js'

const connections = ref([])
const databases = ref([])
const connId = ref('')
const database = ref('')
const messages = ref([])
const input = ref('')
const busy = ref(false)
const msgBox = ref(null)
const sessions = ref([])
const currentSessionId = ref('')
const currentTaskId = ref('')
const liveProgress = ref('')

const connName = computed(() => connections.value.find(c => c.id === connId.value)?.name || '')

async function loadConnections() {
  try {
    const r = await listConnections()
    connections.value = r.connections || []
    if (!connId.value && connections.value.length) {
      connId.value = connections.value[0].id
      await onConnChange()
    }
  } catch {}
}

async function onConnChange() {
  databases.value = []
  database.value = ''
  if (!connId.value) return
  try {
    const r = await listDatabases({ conn: connId.value })
    databases.value = r.databases || []
  } catch {}
}

// 只保留最近 4 轮作为上下文
const history = computed(() => {
  const qa = []
  for (const m of messages.value) {
    if (m.role === 'user') qa.push({ q: m.content })
    else if (qa.length && !qa[qa.length - 1].a) qa[qa.length - 1].a = m.content
  }
  return qa.slice(-4)
})

async function loadSessions() {
  try {
    const r = await listChatSessions()
    sessions.value = r.sessions || []
  } catch {}
}

async function selectSession(id) {
  try {
    const s = await getChatSession(id)
    currentSessionId.value = id
    messages.value = (s.messages || []).map(m => ({
      role: m.role,
      content: m.content,
      sql: m.sql || '',
      rowCount: m.row_count,
      trajectory: m.trajectory || []
    }))
    await scrollBottom()
  } catch {}
}

function newChat() {
  currentSessionId.value = ''
  messages.value = []
}

async function removeSession(id) {
  try {
    await ElMessageBox.confirm('删除该会话及其全部消息?', '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteChatSession(id)
    if (currentSessionId.value === id) newChat()
    await loadSessions()
  } catch {}
}

async function send() {
  const q = input.value.trim()
  if (!q || busy.value) return
  messages.value.push({ role: 'user', content: q })
  input.value = ''
  busy.value = true
  liveProgress.value = ''
  await scrollBottom()
  try {
    // 1) 启动任务
    const start = await startChatTask({
      question: q,
      conn: connId.value,
      database: database.value || '',
      history: history.value.slice(0, -1)
    })
    const tid = start.task_id
    currentTaskId.value = tid
    currentSessionId.value = tid

    // 2) SSE 接收进度与结果
    await new Promise((resolve, reject) => {
      const es = new EventSource(`/api/chat/stream/${tid}`)
      es.onmessage = ev => {
        let d = {}
        try { d = JSON.parse(ev.data) } catch { return }
        if (d.type === 'progress') {
          liveProgress.value = d.msg || ''
        } else if (d.type === 'result') {
          const r = d.result || {}
          messages.value.push({
            role: 'assistant',
            content: r.answer || '(空回答)',
            sql: r.sql,
            rowCount: r.row_count_total,
            trajectory: r.trajectory || []
          })
          es.close(); resolve()
        } else if (d.type === 'cancelled') {
          messages.value.push({ role: 'assistant', content: '（已取消）' })
          es.close(); resolve()
        } else if (d.type === 'error') {
          messages.value.push({ role: 'assistant', content: `出错了: ${d.error || '未知错误'}` })
          es.close(); resolve()
        }
        scrollBottom()
      }
      es.onerror = () => { es.close(); reject(new Error('连接中断')) }
    })
    await loadSessions()
  } catch (e) {
    const msg = e.response?.data?.error || e.message || '请求失败'
    messages.value.push({ role: 'assistant', content: `出错了: ${msg}` })
    await loadSessions()
  } finally {
    busy.value = false
    liveProgress.value = ''
    currentTaskId.value = ''
    await scrollBottom()
  }
}

async function cancelTask() {
  if (!currentTaskId.value) return
  try {
    await cancelChatTask(currentTaskId.value)
  } catch {}
}

function fmtTime(ts) {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
  })
}

// 轨迹步数 = assistant 步 + 工具执行步 (不含 final)
function trajStepCount(traj) {
  return (traj || []).filter(s => s.iter !== 'final').length
}

function fmtArgs(args) {
  try {
    return JSON.stringify(args, null, 2)
  } catch {
    return String(args)
  }
}

async function scrollBottom() {
  await nextTick()
  const box = msgBox.value?.$el?.parentElement || msgBox.value
  if (box) box.scrollTop = box.scrollHeight
}

onMounted(async () => {
  await Promise.all([loadConnections(), loadSessions()])
})
</script>

<style scoped>
.bubble {
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 14px;
  line-height: 1.6;
}
.bubble.user {
  background: #409eff;
  color: #fff;
  border-top-right-radius: 2px;
}
.bubble.assistant {
  background: #f4f4f5;
  color: #303133;
  border-top-left-radius: 2px;
}
.sql {
  margin: 0;
  padding: 10px;
  background: #282c34;
  color: #98c379;
  border-radius: 6px;
  font-size: 13px;
  overflow-x: auto;
  white-space: pre-wrap;
}
.traj-step {
  padding: 6px 0;
  border-bottom: 1px dashed #e4e7ed;
}
.traj-step:last-child {
  border-bottom: 0;
}
.traj-head {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: 12px;
}
.traj-badge {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
}
.traj-badge.tool {
  background: #f0f9eb;
  color: #67c23a;
}
.traj-badge.assistant {
  background: #ecf5ff;
  color: #409eff;
}
.traj-tool {
  font-weight: 600;
  color: #e6a23c;
  font-family: monospace;
}
.traj-iter {
  margin-left: auto;
  color: #c0c4cc;
}
.traj-content {
  margin-top: 4px;
  font-size: 12px;
  color: #606266;
  white-space: pre-wrap;
  max-height: 120px;
  overflow-y: auto;
}
.traj-pre {
  margin: 4px 0 0;
  padding: 6px;
  background: #282c34;
  color: #abb2bf;
  border-radius: 4px;
  font-size: 12px;
  overflow-x: auto;
  white-space: pre-wrap;
  max-height: 150px;
  overflow-y: auto;
}
.live-progress {
  font-family: monospace;
  font-size: 12px;
  background: #f4f4f5;
  padding: 6px 10px;
  border-radius: 6px;
  white-space: pre-wrap;
  max-height: 150px;
  overflow-y: auto;
}
.session-item {
  padding: 8px 10px;
  border-radius: 6px;
  cursor: pointer;
  margin-top: 6px;
}
.session-item:hover {
  background: #f5f7fa;
}
.session-item.active {
  background: #ecf5ff;
}
.session-title {
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.session-time {
  font-size: 11px;
  color: #909399;
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 2px;
}
.session-del {
  cursor: pointer;
}
.session-del:hover {
  color: #f56c6c;
}
</style>
