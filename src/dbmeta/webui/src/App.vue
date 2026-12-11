<template>
  <!-- 登录页: 纯路由出口, 不带侧边栏/头部 -->
  <router-view v-if="isLoginPage" />

  <el-container v-else style="height: 100vh">
    <el-aside width="220px" style="background: #001529">
      <div class="logo">
        <el-icon :size="22" color="#fff"><DataAnalysis /></el-icon>
        <span>dbmeta</span>
        <small style="color: #8c8c8c; font-size: 11px; margin-left: 4px">v0.13.2</small>
      </div>
      <el-menu
        :default-active="$route.path"
        router
        background-color="#001529"
        text-color="#bfcbd9"
        active-text-color="#fff"
      >
        <el-menu-item index="/dashboard">
          <el-icon><DataAnalysis /></el-icon>
          <span>健康仪表板</span>
        </el-menu-item>
        <el-menu-item index="/chat">
          <el-icon><ChatDotRound /></el-icon>
          <span>问库对话</span>
        </el-menu-item>
        <el-menu-item index="/memories">
          <el-icon><Collection /></el-icon>
          <span>记忆库</span>
        </el-menu-item>
        <el-menu-item index="/reports">
          <el-icon><Document /></el-icon>
          <span>报告历史</span>
        </el-menu-item>
        <el-menu-item index="/audit">
          <el-icon><Clock /></el-icon>
          <span>审计日志</span>
        </el-menu-item>
        <el-menu-item v-if="isAdmin" index="/users">
          <el-icon><UserFilled /></el-icon>
          <span>用户管理</span>
        </el-menu-item>
        <el-menu-item v-if="isAdmin" index="/settings">
          <el-icon><Setting /></el-icon>
          <span>设置</span>
        </el-menu-item>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header style="background: #fff; box-shadow: 0 1px 4px rgba(0,0,0,0.04); padding: 0 20px; line-height: 60px">
        <span style="font-size: 16px; font-weight: 600">{{ $route.meta.title || 'dbmeta' }}</span>
        <span class="header-right">
          <el-tag v-if="dbType" :type="dbType === 'postgres' ? 'success' : 'warning'" size="small">
            {{ dbType.toUpperCase() }}
          </el-tag>
          <el-dropdown v-if="auth.authenticated" trigger="click" @command="onCommand">
            <span class="user">
              <el-icon><UserFilled /></el-icon>
              <span>{{ auth.username || 'admin' }}</span>
              <el-tag size="small" type="info" style="margin-left: 4px">{{ roleLabel }}</el-tag>
              <el-icon><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  {{ auth.username || 'anonymous' }}
                </el-dropdown-item>
                <el-dropdown-item command="password">
                  <el-icon><Key /></el-icon>
                  修改密码
                </el-dropdown-item>
                <el-dropdown-item v-if="isAdmin" command="users">
                  <el-icon><User /></el-icon>
                  用户管理
                </el-dropdown-item>
                <el-dropdown-item divided command="logout">
                  <el-icon><SwitchButton /></el-icon>
                  退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </span>
      </el-header>
      <el-main>
        <router-view />
      </el-main>
    </el-container>

    <!-- 修改密码对话框 -->
    <el-dialog v-model="pwdDialog" title="修改密码" width="420">
      <el-form :model="pw" label-width="90">
        <el-form-item label="当前密码">
          <el-input v-model="pw.old" type="password" show-password />
        </el-form-item>
        <el-form-item label="新密码">
          <el-input v-model="pw.new" type="password" show-password placeholder="至少 6 位" />
        </el-form-item>
        <el-form-item label="确认">
          <el-input v-model="pw.confirm" type="password" show-password />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="pwdDialog = false">取消</el-button>
        <el-button type="primary" :loading="pwdLoading" @click="changePwd">保存</el-button>
      </template>
    </el-dialog>
  </el-container>
</template>

<script setup>
import { ref, onMounted, watch, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { doctor, changeMyPassword } from './api.js'
import { auth, doLogout, isAdmin } from './auth.js'

const route = useRoute()
const router = useRouter()
const dbType = ref('')
const pwdDialog = ref(false)
const pwdLoading = ref(false)
const pw = ref({ old: '', new: '', confirm: '' })

const isLoginPage = computed(() => route.path === '/login' || route.path === '/invite')
const roleLabel = computed(() => ({ admin: '管理员', editor: '编辑者', viewer: '只读' }[auth.role] || auth.role))

async function loadDoctor() {
  if (isLoginPage.value) return
  try {
    const r = await doctor()
    dbType.value = r.db_type || ''
  } catch (e) {
    dbType.value = ''
  }
}
onMounted(loadDoctor)
watch(() => route.fullPath, loadDoctor)

async function changePwd() {
  if (pw.value.new.length < 6) {
    ElMessage.warning('新密码至少 6 位')
    return
  }
  if (pw.value.new !== pw.value.confirm) {
    ElMessage.warning('两次输入不一致')
    return
  }
  pwdLoading.value = true
  try {
    await changeMyPassword({ old_password: pw.value.old, new_password: pw.value.new })
    ElMessage.success('密码已更新')
    pwdDialog.value = false
    pw.value = { old: '', new: '', confirm: '' }
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '修改失败')
  } finally {
    pwdLoading.value = false
  }
}

async function onCommand(cmd) {
  if (cmd === 'password') {
    pwdDialog.value = true
    return
  }
  if (cmd === 'users') {
    router.push('/users')
    return
  }
  if (cmd !== 'logout') return
  try {
    await ElMessageBox.confirm('确定退出登录?', '提示', { type: 'warning' })
  } catch (e) {
    return  // 用户取消
  }
  await doLogout()
  ElMessage.success('已退出登录')
  router.replace('/login')
}
</script>

<style scoped>
.logo {
  height: 60px;
  display: flex;
  align-items: center;
  padding: 0 18px;
  color: #fff;
  font-size: 17px;
  font-weight: 600;
  border-bottom: 1px solid #002140;
  gap: 8px;
}
.header-right {
  float: right;
  display: flex;
  align-items: center;
  gap: 14px;
  color: #909399;
  font-size: 13px;
}
.user {
  display: flex;
  align-items: center;
  gap: 4px;
  color: #303133;
  font-size: 13px;
  cursor: pointer;
  outline: none;
}
.el-menu { border-right: 0; }
.el-main { padding: 20px; background: #f5f7fa; }
</style>
