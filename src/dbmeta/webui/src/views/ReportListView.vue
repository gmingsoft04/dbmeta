<template>
  <div>
    <div class="page-header">
      <div>
        <h2>报告历史</h2>
        <p class="desc">所有已生成的体检报告，按时间倒序</p>
      </div>
      <el-button @click="loadReports" :loading="loading">刷新</el-button>
    </div>

    <el-card>
      <el-form :inline="true" @submit.prevent="loadReports">
        <el-form-item label="数据库">
          <el-input
            v-model="filterDb"
            placeholder="模糊搜索 (agent_base...)"
            clearable
            style="width: 240px"
            @keyup.enter="loadReports"
            @clear="loadReports"
          />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="loadReports">查询</el-button>
        </el-form-item>
        <el-form-item v-if="canEdit()" style="float: right">
          <el-button type="success" :icon="Promotion" @click="showNewReport = true">
            新建体检
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card style="margin-top: 12px">
      <el-table :data="filtered" stripe v-loading="loading" empty-text="还没有报告 — 点击右上角'新建体检'">
        <el-table-column prop="filename" label="文件名" min-width="280">
          <template #default="{ row }">
            <el-link type="primary" @click="open(row)">{{ row.filename }}</el-link>
          </template>
        </el-table-column>
        <el-table-column prop="database" label="库" width="120" />
        <el-table-column label="实例" width="110">
          <template #default="{ row }">{{ row.connection || '—' }}</template>
        </el-table-column>
        <el-table-column label="大小" prop="size_human" width="100" align="right" />
        <el-table-column label="生成时间" prop="mtime" width="180" />
        <el-table-column label="操作" width="100">
          <template #default="{ row }">
            <el-button size="small" text @click="open(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新建体检对话框 -->
    <el-dialog v-model="showNewReport" title="新建体检" width="500">
      <el-form :model="newForm" label-width="100">
        <el-form-item v-if="connections.length" label="数据库实例" required>
          <el-select v-model="newForm.conn" style="width: 100%" @change="loadDatabases">
            <el-option
              v-for="c in connections"
              :key="c.id"
              :label="`${c.name} (${c.db_type})`"
              :value="c.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="数据库" required>
          <el-select v-model="newForm.database" filterable placeholder="选择库" style="width: 100%">
            <el-option v-for="d in databases" :key="d.database" :label="`${d.database} (${d.tables} 表)`" :value="d.database" />
          </el-select>
        </el-form-item>
        <el-form-item label="策略">
          <el-radio-group v-model="newForm.strategy">
          <el-radio value="parallel">Parallel (推荐)</el-radio>
          <el-radio value="sequential">Sequential</el-radio>
          <el-radio value="plan_execute">Plan-Execute (规划式)</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="LLM Provider">
          <el-input v-model="newForm.provider" placeholder="auto" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showNewReport = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="startReport">开始体检</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Promotion } from '@element-plus/icons-vue'
import { canEdit } from '../auth.js'
import { listReports, listDatabases, generateReport, listConnections } from '../api.js'

const route = useRoute()
const router = useRouter()

const reports = ref([])
const databases = ref([])
const connections = ref([])
const loading = ref(false)
const generating = ref(false)
const filterDb = ref('')
const showNewReport = ref(false)
const newForm = ref({ conn: '', database: '', strategy: 'parallel', provider: 'auto' })

async function loadReports() {
  loading.value = true
  try {
    const r = await listReports()
    reports.value = r.reports || []
  } finally {
    loading.value = false
  }
}

async function loadDatabases() {
  try {
    const r = await listDatabases({ conn: newForm.value.conn })
    databases.value = r.databases || []
    if (newForm.value.database && !databases.value.some(d => d.database === newForm.value.database)) {
      newForm.value.database = ''
    }
  } catch {}
}

async function loadConnections() {
  try {
    const r = await listConnections()
    connections.value = r.connections || []
    if (!newForm.value.conn && connections.value.length) {
      newForm.value.conn = connections.value[0].id
    }
  } catch {}
}

const filtered = computed(() => {
  if (!filterDb.value) return reports.value
  const f = filterDb.value.toLowerCase()
  return reports.value.filter(r =>
    r.database.toLowerCase().includes(f) || r.filename.toLowerCase().includes(f)
  )
})

function open(row) {
  router.push({ name: 'report-detail', params: { filename: row.filename } })
}

async function startReport() {
  if (!newForm.value.database) {
    ElMessage.warning('请选库')
    return
  }
  generating.value = true
  try {
    const r = await generateReport(newForm.value)
    ElMessage.success(`报告已生成: ${r.file}`)
    showNewReport.value = false
    await loadReports()
    open({ filename: r.file.split(/[\\/]/).pop() })
  } catch (e) {
    // api.js 拦截器已显示
  } finally {
    generating.value = false
  }
}

onMounted(async () => {
  await loadConnections()
  await Promise.all([loadReports(), loadDatabases()])
  // 支持从 dashboard 跳转过来时预填 database (带来源实例)
  if (route.query.conn) {
    newForm.value.conn = route.query.conn
    await loadDatabases()
  }
  if (route.query.db) {
    newForm.value.database = route.query.db
    showNewReport.value = true
  }
})
watch(
  () => route.query.db,
  v => {
    if (v) {
      newForm.value.database = v
      if (route.query.conn) newForm.value.conn = route.query.conn
      showNewReport.value = true
    }
  }
)
</script>
