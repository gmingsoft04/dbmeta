<template>
  <div>
    <div class="page-header">
      <div>
        <h2>健康仪表板</h2>
        <p class="desc">实例内所有业务库的容量、表数量、最近写入时间</p>
      </div>
      <div style="display: flex; gap: 8px; align-items: center">
        <el-select
          v-model="connId"
          placeholder="选择数据库实例"
          style="width: 240px"
          @change="load"
        >
          <el-option v-for="c in connections" :key="c.id" :label="c.name" :value="c.id">
            <span>{{ c.name }}</span>
            <span style="float: right; color: #999; font-size: 12px">
              {{ c.db_type }} · {{ c.host }}
            </span>
          </el-option>
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
      </div>
    </div>

    <!-- 总览 metric -->
    <el-row :gutter="16" v-if="summary">
      <el-col :span="6">
        <div class="metric-card">
          <div class="label">业务库总数</div>
          <div class="value">{{ summary.databases }}</div>
          <div class="sub">{{ connName || (summary.db_type || 'mysql') + ' 实例' }}</div>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="metric-card">
          <div class="label">表总数</div>
          <div class="value">{{ summary.total_tables }}</div>
          <div class="sub">跨所有业务库</div>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="metric-card">
          <div class="label">总容量</div>
          <div class="value">{{ summary.total_size }}</div>
          <div class="sub">data + index</div>
        </div>
      </el-col>
      <el-col :span="6">
        <div class="metric-card">
          <div class="label">最活跃库</div>
          <div class="value" style="font-size: 18px; line-height: 36px">
            {{ summary.most_active_db || '—' }}
          </div>
          <div class="sub">{{ summary.most_active_when || '无数据' }}</div>
        </div>
      </el-col>
    </el-row>

    <el-row :gutter="16" style="margin-top: 16px">
      <el-col :span="14">
        <el-card>
          <template #header>
            <span>各库容量分布 (Top 20)</span>
            <el-tag v-if="lastUpdate" type="info" size="small" style="margin-left: 8px">
              {{ lastUpdate }}
            </el-tag>
          </template>
          <v-chart
            v-if="chartOption"
            :option="chartOption"
            style="height: 380px"
            autoresize
          />
        </el-card>
      </el-col>
      <el-col :span="10">
        <el-card>
          <template #header><span>业务库列表</span></template>
          <el-table :data="databases" stripe size="small" max-height="380">
            <el-table-column prop="database" label="库" />
            <el-table-column prop="tables" label="表" width="60" align="right" />
            <el-table-column prop="size" label="容量" width="90" align="right" />
            <el-table-column prop="last_update" label="最近更新" />
            <el-table-column label="" width="80">
              <template #default="{ row }">
                <el-button size="small" text @click="goReport(row.database)">
                  体检
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { listConnections, listDatabases } from '../api.js'
import VChart from 'vue-echarts'
import { use } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent, DataZoomComponent } from 'echarts/components'

use([CanvasRenderer, BarChart, GridComponent, TooltipComponent, LegendComponent, DataZoomComponent])

const router = useRouter()
const loading = ref(false)
const databases = ref([])
const dbType = ref('')
const lastUpdate = ref('')
const connections = ref([])
const connId = ref('')
const connName = computed(() => connections.value.find(c => c.id === connId.value)?.name || '')

async function loadConnections() {
  try {
    const r = await listConnections()
    connections.value = r.connections || []
    if (!connId.value && connections.value.length) {
      connId.value = connections.value[0].id
    }
  } catch {}
}

async function load() {
  loading.value = true
  try {
    const r = await listDatabases({ conn: connId.value })
    dbType.value = r.db_type || ''
    databases.value = r.databases || []
    lastUpdate.value = new Date().toLocaleTimeString('zh-CN')
  } catch (e) {
    // api.js 拦截器已提示具体原因 (503 时给出 DB 环境变量提示)
    databases.value = []
  } finally {
    loading.value = false
  }
}

const summary = computed(() => {
  const dbs = databases.value
  if (!dbs.length) return null
  const totalTables = dbs.reduce((s, d) => s + (d.tables || 0), 0)
  const totalBytes = dbs.reduce((s, d) => s + (d.size_bytes || 0), 0)
  const sorted = [...dbs].sort((a, b) => (a.last_update > b.last_update ? -1 : 1))
  return {
    databases: dbs.length,
    db_type: dbType.value,
    total_tables: totalTables,
    total_size: humanSize(totalBytes),
    most_active_db: sorted[0]?.database || '',
    most_active_when: sorted[0]?.last_update || ''
  }
})

const chartOption = computed(() => {
  const top = [...databases.value].slice(0, 20).reverse()
  if (!top.length) return null
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 100, right: 30, top: 20, bottom: 40 },
    xAxis: {
      type: 'value',
      axisLabel: {
        formatter: v => {
          if (v >= 1024 ** 3) return (v / 1024 ** 3).toFixed(1) + ' GB'
          if (v >= 1024 ** 2) return (v / 1024 ** 2).toFixed(1) + ' MB'
          if (v >= 1024) return (v / 1024).toFixed(1) + ' KB'
          return v + ' B'
        }
      }
    },
    yAxis: { type: 'category', data: top.map(d => d.database) },
    series: [{
      type: 'bar',
      data: top.map(d => d.size_bytes || 0),
      itemStyle: { color: '#409eff' },
      barMaxWidth: 20
    }]
  }
})

function humanSize(b) {
  if (!b) return '0 B'
  if (b >= 1024 ** 3) return (b / 1024 ** 3).toFixed(2) + ' GB'
  if (b >= 1024 ** 2) return (b / 1024 ** 2).toFixed(1) + ' MB'
  if (b >= 1024) return (b / 1024).toFixed(1) + ' KB'
  return b + ' B'
}

function goReport(db) {
  router.push({ name: 'reports', query: { db, conn: connId.value } })
}

onMounted(async () => {
  await loadConnections()
  await load()
})
</script>
