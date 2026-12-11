<template>
  <div>
    <div class="page-header">
      <div>
        <h2>{{ report?.database || filename }} 体检报告</h2>
        <p class="desc" v-if="report">
          生成于 {{ report.generated_at }} · 策略: {{ report.strategy }} · 耗时 {{ report.elapsed }}s
        </p>
      </div>
      <div>
        <el-button @click="$router.push('/reports')">返回列表</el-button>
        <el-button type="primary" @click="download">下载 markdown</el-button>
      </div>
    </div>

    <el-card v-if="loading" v-loading="true" style="min-height: 200px" />
    <el-card v-else-if="error" style="color: #f56c6c">
      报告加载失败: {{ error }}
    </el-card>

    <template v-else-if="report">
      <!-- 专家结论 -->
      <el-card
        v-for="(expert, idx) in report.experts"
        :key="idx"
        class="expert-card"
        :header-class="'expert-header'"
      >
        <template #header>
          <strong>{{ expert.name }}</strong>
          <span class="role">{{ expert.role }}</span>
          <span class="meta">
            耗时 {{ expert.elapsed }}s · tokens {{ expert.tokens }}
          </span>
        </template>
        <pre>{{ expert.result }}</pre>
      </el-card>

      <!-- 最终报告 -->
      <el-card class="final-card" header="📋 最终报告 (主编汇总)">
        <pre>{{ report.final }}</pre>
      </el-card>
    </template>
  </div>
</template>

<script setup>
import { ref, watch, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { getReport } from '../api.js'

const route = useRoute()
const filename = ref(route.params.filename)
const report = ref(null)
const loading = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  report.value = null
  try {
    report.value = await getReport(filename.value)
  } catch (e) {
    error.value = e.message || '未知错误'
  } finally {
    loading.value = false
  }
}

function download() {
  if (!report.value) return
  const md = formatMarkdown(report.value)
  const blob = new Blob([md], { type: 'text/markdown' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename.value
  a.click()
  URL.revokeObjectURL(url)
}

function formatMarkdown(r) {
  let out = `# ${r.database} 数据库体检报告\n\n`
  out += `**生成时间**: ${r.generated_at}  **策略**: ${r.strategy}  **总耗时**: ${r.elapsed}s\n\n`
  out += `## 专家结论\n\n`
  for (const e of r.experts) {
    out += `### ${e.name}（${e.role}，${e.elapsed}s，${e.tokens} tokens）\n\n${e.result}\n\n`
  }
  out += `## 最终报告\n\n${r.final}\n`
  return out
}

watch(() => route.params.filename, v => {
  filename.value = v
  load()
})

onMounted(load)
</script>
