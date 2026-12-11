<template>
  <div class="invite-wrap">
    <div class="invite-card">
      <div class="brand">
        <el-icon :size="34" color="#409eff"><DataAnalysis /></el-icon>
        <div>
          <h1>dbmeta</h1>
          <p class="sub">MySQL / PostgreSQL AI 体检与问库助手</p>
        </div>
      </div>

      <el-skeleton :rows="4" :loading="loading" animated>
        <template #default>
          <!-- 邀请头部 -->
          <div class="hero">
            <h2>你被邀请使用 dbmeta</h2>
            <p>
              用自然语言问库、一键生成数据库体检报告，AI 自动查元数据、给结论、提建议。
              支持 MySQL / PostgreSQL 多实例，全程只读、操作可审计。
            </p>
          </div>

          <!-- 能力介绍 -->
          <div class="features">
            <div class="feature">
              <el-icon :size="22"><ChatDotRound /></el-icon>
              <div>
                <strong>问库对话</strong>
                <span>「哪个库最大？」「哪些表 30 天没更新？」直接问，AI 自己查</span>
              </div>
            </div>
            <div class="feature">
              <el-icon :size="22"><Document /></el-icon>
              <div>
                <strong>一键体检</strong>
                <span>容量 / 新鲜度 / 结构三位专家并行分析，输出可存档的报告</span>
              </div>
            </div>
            <div class="feature">
              <el-icon :size="22"><Lock /></el-icon>
              <div>
                <strong>只读安全</strong>
                <span>所有查询只读、自动限行，写操作一律拒绝；关键操作留痕</span>
              </div>
            </div>
          </div>

          <!-- 注册引导 (三步) -->
          <el-divider />
          <h3 class="steps-title">开始使用</h3>
          <el-steps :active="0" finish-status="success" simple>
            <el-step title="1. 创建账号" />
            <el-step title="2. 登录" />
            <el-step title="3. 问库 / 体检" />
          </el-steps>

          <div class="cta">
            <!-- 注册开启 -->
            <template v-if="info.enabled">
              <el-alert
                v-if="info.invite_required"
                type="warning"
                :closable="false"
                show-icon
                title="本系统开启了邀请码注册，请向邀请人索取邀请码"
                style="margin-bottom: 12px"
              />
              <el-button type="primary" size="large" @click="goRegister">
                立即注册<template v-if="preFilledCode">（已带入邀请码）</template>
              </el-button>
              <p class="hint">
                注册默认角色：{{ roleLabel }}。
                <el-link type="primary" underline="never" @click="goLogin">已有账号？去登录</el-link>
              </p>
            </template>

            <!-- 注册关闭 -->
            <template v-else>
              <el-alert
                type="info"
                :closable="false"
                show-icon
                title="当前未开放自助注册。请联系邀请你的管理员在「用户管理」中为你创建账号，或索取密码重置令牌。"
              />
              <el-button size="large" style="margin-top: 12px" @click="goLogin">返回登录</el-button>
            </template>
          </div>
        </template>
      </el-skeleton>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { registrationInfo } from '../api.js'

const route = useRoute()
const router = useRouter()
const loading = ref(true)
const info = ref({ enabled: false, invite_required: false, default_role: 'viewer' })

const preFilledCode = computed(() => typeof route.query.code === 'string' && route.query.code.length > 0)
const roleLabel = computed(
  () => ({ admin: '管理员', editor: '编辑者（可对话/体检）', viewer: '只读' }[info.value.default_role] || info.value.default_role)
)

async function load() {
  try {
    info.value = await registrationInfo()
  } catch {
    info.value = { enabled: false, invite_required: false, default_role: 'viewer' }
  } finally {
    loading.value = false
  }
}

function goRegister() {
  const q = { mode: 'register' }
  if (preFilledCode.value) q.code = route.query.code
  router.push({ path: '/login', query: q })
}

function goLogin() {
  router.push('/login')
}

onMounted(load)
</script>

<style scoped>
.invite-wrap {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #1f2d3d 0%, #2c3e50 100%);
  padding: 24px;
}
.invite-card {
  width: 640px;
  max-width: 100%;
  background: #fff;
  border-radius: 12px;
  padding: 32px 36px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 18px;
}
.brand h1 {
  margin: 0;
  font-size: 24px;
}
.sub {
  margin: 2px 0 0;
  color: #909399;
  font-size: 13px;
}
.hero h2 {
  margin: 0 0 8px;
  font-size: 20px;
}
.hero p {
  margin: 0;
  color: #606266;
  line-height: 1.7;
}
.features {
  display: grid;
  gap: 12px;
  margin-top: 18px;
}
.feature {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  color: #409eff;
}
.feature strong {
  display: block;
  color: #303133;
  font-size: 14px;
  margin-bottom: 2px;
}
.feature span {
  color: #909399;
  font-size: 12px;
  line-height: 1.6;
}
.steps-title {
  margin: 0 0 12px;
  font-size: 15px;
}
.cta {
  margin-top: 22px;
  text-align: center;
}
.hint {
  margin: 10px 0 0;
  color: #909399;
  font-size: 12px;
}
</style>
