<template>
  <div>
    <div class="page-header">
      <div>
        <h2>记忆库</h2>
        <p class="desc">问库对话与体检自动沉淀的长期事实，检索后注入 AI 的「已知背景」</p>
      </div>
    </div>

    <el-card>
      <el-form :inline="true" @submit.prevent="load">
        <el-form-item label="数据库实例">
          <el-select v-model="connId" placeholder="全部连接" clearable style="width: 220px" @change="load">
            <el-option v-for="c in connections" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词">
          <el-input v-model="q" placeholder="内容过滤" clearable style="width: 200px" @keyup.enter="load" @clear="load" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="load">查询</el-button>
          <el-button @click="clearAll" type="danger" plain>清空全部</el-button>
        </el-form-item>
      </el-form>

      <el-table :data="rows" v-loading="loading" stripe size="small" max-height="520">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="conn_id" label="连接" width="130" show-overflow-tooltip />
        <el-table-column prop="database" label="库" width="140" show-overflow-tooltip />
        <el-table-column prop="content" label="内容" min-width="380" show-overflow-tooltip />
        <el-table-column prop="time" label="写入时间" width="170" />
        <el-table-column label="操作" width="80">
          <template #default="{ row }">
            <el-button size="small" text type="danger" @click="del(row)">删除</el-button>
          </template>
        </el-table-column>
        <el-table-column label="" width="60">
          <template #default="{ row }">
            <el-popover placement="left" width="460" trigger="click">
              <pre class="emb-pre">{{ row.embedding ? '已向量化 (' + row.embedding.length + ' 维)' : '未向量化 (关键词检索)' }}</pre>
              <template #reference>
                <el-button size="small" text>向量</el-button>
              </template>
            </el-popover>
          </template>
        </el-table-column>
      </el-table>
    </el-card>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listConnections, listMemories, deleteMemory, clearMemories } from '../api.js'

const connections = ref([])
const connId = ref('')
const rows = ref([])
const loading = ref(false)
const q = ref('')

async function loadConnections() {
  try {
    const r = await listConnections()
    connections.value = r.connections || []
    if (connections.value.length) connId.value = connections.value[0].id
  } catch {}
}

async function load() {
  loading.value = true
  try {
    const r = await listMemories({ conn_id: connId.value || undefined, q: q.value || undefined, limit: 500 })
    rows.value = r.memories || []
  } catch {
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function del(row) {
  try {
    await ElMessageBox.confirm(`删除该条记忆？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteMemory(row.id)
    ElMessage.success('已删除')
    await load()
  } catch {}
}

async function clearAll() {
  try {
    await ElMessageBox.confirm('清空全部记忆？此操作不可恢复。', '清空确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await clearMemories()
    ElMessage.success('已清空')
    await load()
  } catch {}
}

onMounted(async () => {
  await Promise.all([loadConnections(), load()])
})
</script>

<style scoped>
.emb-pre {
  margin: 0;
  font-size: 12px;
  white-space: pre-wrap;
}
</style>
