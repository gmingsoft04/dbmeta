<template>
  <div>
    <div class="page-header">
      <div>
        <h2>审计日志</h2>
        <p class="desc">关键操作留痕：登录、连接与配置变更、体检生成、问库对话等（保留 90 天）</p>
      </div>
      <div style="display: flex; gap: 8px">
        <el-button @click="load">刷新</el-button>
        <el-button type="primary" @click="exportCsv">导出 CSV</el-button>
      </div>
    </div>

    <el-card>
      <el-form :inline="true" @submit.prevent="load">
        <el-form-item label="动作">
          <el-input v-model="fAction" placeholder="如 chat.ask / auth.login" clearable style="width: 200px" @keyup.enter="load" @clear="load" />
        </el-form-item>
        <el-form-item label="用户">
          <el-input v-model="fUser" placeholder="如 admin" clearable style="width: 140px" @keyup.enter="load" @clear="load" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load">查询</el-button>
        </el-form-item>
        <el-form-item style="margin-left: auto">
          <span style="color: #909399; font-size: 12px">共 {{ total }} 条</span>
        </el-form-item>
      </el-form>

      <el-table :data="rows" v-loading="loading" stripe size="small" max-height="560">
        <el-table-column prop="time" label="时间" width="170" />
        <el-table-column prop="user" label="用户" width="110" />
        <el-table-column prop="ip" label="来源 IP" width="130" />
        <el-table-column prop="action" label="动作" width="160" />
        <el-table-column prop="resource" label="资源" min-width="140" show-overflow-tooltip />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag
              size="small"
              :type="row.status === 'ok' ? 'success' : row.status === 'denied' ? 'danger' : 'warning'"
            >
              {{ row.status }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="详情" min-width="220">
          <template #default="{ row }">
            <el-popover placement="left" width="480" trigger="click">
              <pre class="detail-pre">{{ fmtDetail(row.detail) }}</pre>
              <template #reference>
                <el-button size="small" text>查看</el-button>
              </template>
            </el-popover>
          </template>
        </el-table-column>
      </el-table>

      <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 10px; align-items: center">
        <span style="color: #909399; font-size: 12px">
          第 {{ offset + 1 }}–{{ offset + rows.length }} 条
        </span>
        <el-button size="small" :disabled="offset === 0" @click="prevPage">上一页</el-button>
        <el-button size="small" :disabled="rows.length < limit" @click="nextPage">下一页</el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { fetchAudit } from '../api.js'

const rows = ref([])
const loading = ref(false)
const fAction = ref('')
const fUser = ref('')
const limit = 50
const offset = ref(0)

async function load() {
  loading.value = true
  try {
    const params = { limit, offset: offset.value }
    if (fAction.value.trim()) params.action = fAction.value.trim()
    if (fUser.value.trim()) params.user = fUser.value.trim()
    const r = await fetchAudit(params)
    rows.value = r.entries || []
  } catch {
    rows.value = []
  } finally {
    loading.value = false
  }
}

function prevPage() {
  offset.value = Math.max(0, offset.value - limit)
  load()
}
function nextPage() {
  offset.value += limit
  load()
}

function fmtDetail(d) {
  if (!d || typeof d !== 'object') return String(d ?? '—')
  return JSON.stringify(d, null, 2)
}

onMounted(load)
</script>

<style scoped>
.detail-pre {
  margin: 0;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 300px;
  overflow-y: auto;
}
</style>
