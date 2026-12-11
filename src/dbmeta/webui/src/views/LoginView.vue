<template>
  <div class="login-wrap">
    <el-card class="login-card" shadow="always">
      <div class="brand">
        <el-icon :size="26" color="#409eff"><DataAnalysis /></el-icon>
        <div>
          <h1>dbmeta</h1>
          <p class="sub">MySQL / PostgreSQL AI 体检</p>
        </div>
      </div>

      <!-- 登录面板 -->
      <template v-if="mode === 'login'">
        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-position="top"
          @keyup.enter="submit"
        >
          <el-form-item label="用户名" prop="username">
            <el-input
              v-model="form.username"
              size="large"
              placeholder="请输入用户名"
              autocomplete="username"
              :prefix-icon="User"
            />
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              size="large"
              show-password
              placeholder="请输入密码"
              autocomplete="current-password"
              :prefix-icon="Lock"
            />
          </el-form-item>
          <el-form-item>
            <el-button
              type="primary"
              size="large"
              style="width: 100%"
              :loading="loading"
              @click="submit"
            >
              登录
            </el-button>
          </el-form-item>
        </el-form>
        <el-alert
          v-if="error"
          type="error"
          :title="error"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
        />
        <p class="tip">
          未登录无法访问数据；登录状态默认保持 7 天。
          <el-link type="primary" underline="never" @click="switchMode('reset')">忘记密码？</el-link>
          <template v-if="reg.enabled">
            <el-divider style="margin: 10px 0" />
            <el-button type="success" size="large" style="width: 100%" @click="switchMode('register')">
              没有账号？注册
            </el-button>
          </template>
          <template v-else>
            <span style="display: block; margin-top: 8px; color: #c0c4cc">未开放自助注册，请联系管理员开通账号</span>
          </template>
        </p>
      </template>

      <!-- 注册面板 (由系统配置开关控制; 可选邀请码) -->
      <template v-else-if="mode === 'register'">
        <el-alert
          v-if="reg.invite_required"
          type="warning"
          :closable="false"
          show-icon
          title="本系统开启了邀请码注册，请填写邀请人提供的邀请码"
          style="margin-bottom: 14px"
        />
        <el-alert
          v-else
          type="info"
          :closable="false"
          show-icon
          :title="`注册后默认角色：${regRoleLabel}`"
          style="margin-bottom: 14px"
        />
        <el-form ref="regRef" :model="regForm" :rules="regRules" label-position="top">
          <el-form-item label="用户名" prop="username">
            <el-input v-model="regForm.username" size="large" placeholder="2-32 位字母/数字/_/.-" :prefix-icon="User" />
          </el-form-item>
          <el-form-item v-if="reg.invite_required" label="邀请码" prop="invite_code">
            <el-input v-model="regForm.invite_code" size="large" placeholder="请输入邀请码" />
          </el-form-item>
          <el-form-item label="密码" prop="password">
            <el-input v-model="regForm.password" type="password" size="large" show-password placeholder="至少 6 位" :prefix-icon="Lock" />
          </el-form-item>
          <el-form-item label="确认密码" prop="confirm">
            <el-input v-model="regForm.confirm" type="password" size="large" show-password placeholder="再次输入" :prefix-icon="Lock" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" size="large" style="width: 100%" :loading="loading" @click="submitRegister">
              注册并登录
            </el-button>
          </el-form-item>
        </el-form>
        <el-alert
          v-if="error"
          type="error"
          :title="error"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
        />
        <p class="tip">
          <el-link type="primary" underline="never" @click="switchMode('login')">已有账号？返回登录</el-link>
        </p>
      </template>

      <!-- 忘记密码: 用管理员发放的一次性重置令牌 -->
      <template v-else>
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="请联系管理员在「用户管理」里为你生成一次性重置令牌（30 分钟有效），然后在下方设置新密码。"
          style="margin-bottom: 14px"
        />
        <el-form ref="resetRef" :model="resetForm" :rules="resetRules" label-position="top">
          <el-form-item label="重置令牌" prop="token">
            <el-input v-model="resetForm.token" type="textarea" :rows="2" placeholder="粘贴管理员提供的令牌" />
          </el-form-item>
          <el-form-item label="新密码" prop="new_password">
            <el-input v-model="resetForm.new_password" type="password" size="large" show-password placeholder="至少 6 位" :prefix-icon="Lock" />
          </el-form-item>
          <el-form-item label="确认新密码" prop="confirm">
            <el-input v-model="resetForm.confirm" type="password" size="large" show-password placeholder="再次输入" :prefix-icon="Lock" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" size="large" style="width: 100%" :loading="loading" @click="submitReset">
              重置密码
            </el-button>
          </el-form-item>
        </el-form>
        <el-alert
          v-if="error"
          type="error"
          :title="error"
          :closable="false"
          show-icon
          style="margin-bottom: 12px"
        />
        <p class="tip">
          <el-link type="primary" underline="never" @click="switchMode('login')">返回登录</el-link>
        </p>
      </template>
    </el-card>

    <!-- 首次登录/被重置后强制改密 -->
    <el-dialog v-model="mustChange" title="请设置新密码" width="420" :show-close="false" :close-on-click-modal="false">
      <el-alert type="warning" :closable="false" show-icon title="你的密码由管理员设置，首次登录需修改。" style="margin-bottom: 12px" />
      <el-form :model="pwForm" label-width="90">
        <el-form-item label="新密码">
          <el-input v-model="pwForm.new_password" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item label="确认">
          <el-input v-model="pwForm.confirm" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button type="primary" :loading="loading" @click="submitFirstChange">保存并进入</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock } from '@element-plus/icons-vue'
import { doLogin } from '../auth.js'
import { changeMyPassword, resetPasswordWithToken, registrationInfo, register } from '../api.js'

const route = useRoute()
const router = useRouter()

const mode = ref('login')
const formRef = ref()
const resetRef = ref()
const loading = ref(false)
const error = ref('')
const mustChange = ref(false)
const currentPassword = ref('')
const form = reactive({ username: '', password: '' })
const resetForm = reactive({ token: '', new_password: '', confirm: '' })
const pwForm = reactive({ new_password: '', confirm: '' })
const regRef = ref()
const reg = ref({ enabled: false, invite_required: false, default_role: 'viewer' })
const regForm = reactive({ username: '', password: '', confirm: '', invite_code: '' })
const regRoleLabel = computed(
  () =>
    ({ admin: '管理员', editor: '编辑者（可对话/体检）', viewer: '只读' }[reg.value.default_role] ||
    reg.value.default_role)
)

const rules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }]
}

function sameAsNew(rule, value, cb) {
  const src = rule.field === 'confirm' ? (mode.value === 'login' ? pwForm : resetForm) : null
  const expected = src ? src.new_password : ''
  if (value !== expected) cb(new Error('两次输入的密码不一致'))
  else cb()
}

const resetRules = {
  token: [{ required: true, message: '请输入重置令牌', trigger: 'blur' }],
  new_password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 6, message: '至少 6 位', trigger: 'blur' }
  ],
  confirm: [{ required: true, validator: sameAsNew, trigger: 'blur' }]
}

function confirmMatches(form, value, cb) {
  if (value !== form.password) cb(new Error('两次输入的密码不一致'))
  else cb()
}

const regRules = {
  username: [
    { required: true, message: '请输入用户名', trigger: 'blur' },
    { pattern: /^[A-Za-z0-9_.-]{2,32}$/, message: '2-32 位字母/数字/_/.-', trigger: 'blur' }
  ],
  invite_code: [{ required: true, message: '请输入邀请码', trigger: 'blur' }],
  password: [
    { required: true, message: '请输入密码', trigger: 'blur' },
    { min: 6, message: '至少 6 位', trigger: 'blur' }
  ],
  confirm: [{ required: true, validator: (r, v, cb) => confirmMatches(regForm, v, cb), trigger: 'blur' }]
}

async function loadRegistration() {
  try {
    reg.value = await registrationInfo()
  } catch {
    reg.value = { enabled: false, invite_required: false, default_role: 'viewer' }
  }
  // 邀请页跳转: /login?mode=register&code=XXX
  if (route.query.mode === 'register' && reg.value.enabled) {
    mode.value = 'register'
    if (typeof route.query.code === 'string') regForm.invite_code = route.query.code
  }
}

function switchMode(m) {
  mode.value = m
  error.value = ''
}

async function submitRegister() {
  if (loading.value) return
  const ok = await regRef.value?.validate().catch(() => false)
  if (!ok) return
  loading.value = true
  error.value = ''
  try {
    const r = await register({
      username: regForm.username.trim(),
      password: regForm.password,
      invite_code: regForm.invite_code.trim()
    })
    // 注册接口已自动建立 session; 同步前端登录态
    const { auth } = await import('../auth.js')
    auth.authenticated = true
    auth.username = r.username
    auth.role = r.role || 'viewer'
    auth.ready = true
    ElMessage.success('注册成功，欢迎使用 dbmeta')
    router.replace('/dashboard')
  } catch (e) {
    error.value = e.response?.data?.error || '注册失败, 请重试'
  } finally {
    loading.value = false
  }
}

function redirectAfterLogin() {
  const raw = typeof route.query.redirect === 'string' ? route.query.redirect : ''
  let target = '/dashboard'
  if (raw.startsWith('/webui/')) {
    const stripped = raw.slice('/webui'.length)
    // 防开放重定向 + 防跳回登录页死循环
    if (stripped.startsWith('/') && !stripped.startsWith('/login')) target = stripped
  }
  router.replace(target)
}

async function submit() {
  if (loading.value) return
  const ok = await formRef.value?.validate().catch(() => false)
  if (!ok) return
  loading.value = true
  error.value = ''
  try {
    const r = await doLogin(form.username, form.password)
    currentPassword.value = form.password
    if (r.must_change_pwd) {
      mustChange.value = true
      return
    }
    ElMessage.success('登录成功')
    redirectAfterLogin()
  } catch (e) {
    error.value = e.response?.data?.error || '登录失败, 请重试'
  } finally {
    loading.value = false
  }
}

async function submitFirstChange() {
  if (pwForm.new_password.length < 6) {
    ElMessage.warning('新密码至少 6 位')
    return
  }
  if (pwForm.new_password !== pwForm.confirm) {
    ElMessage.warning('两次输入不一致')
    return
  }
  loading.value = true
  try {
    await changeMyPassword({ old_password: currentPassword.value, new_password: pwForm.new_password })
    ElMessage.success('密码已更新')
    mustChange.value = false
    redirectAfterLogin()
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '修改失败')
  } finally {
    loading.value = false
  }
}

async function submitReset() {
  if (loading.value) return
  const ok = await resetRef.value?.validate().catch(() => false)
  if (!ok) return
  loading.value = true
  error.value = ''
  try {
    await resetPasswordWithToken({ token: resetForm.token.trim(), new_password: resetForm.new_password })
    ElMessage.success('密码已重置, 请用新密码登录')
    form.username = ''
    form.password = ''
    switchMode('login')
  } catch (e) {
    error.value = e.response?.data?.error || '重置失败'
  } finally {
    loading.value = false
  }
}

onMounted(loadRegistration)
</script>

<style scoped>
.login-wrap {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(135deg, #1f2d3d 0%, #2c3e50 100%);
}
.login-card {
  width: 400px;
  border-radius: 10px;
}
.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}
.brand h1 {
  margin: 0;
  font-size: 22px;
}
.sub {
  margin: 2px 0 0;
  color: #909399;
  font-size: 12px;
}
.tip {
  margin: 8px 0 0;
  color: #909399;
  font-size: 12px;
}
</style>
