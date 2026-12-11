<template>
  <div>
    <div class="page-header">
      <div>
        <h2>用户管理</h2>
        <p class="desc">角色：admin 全部权限 · editor 可对话/体检/配置连接 · viewer 只读查看</p>
      </div>
      <el-button type="primary" @click="openDialog()">新建用户</el-button>
    </div>

    <el-card>
      <el-table :data="users" v-loading="loading" stripe size="small">
        <el-table-column prop="username" label="用户名" min-width="140" />
        <el-table-column label="角色" width="120">
          <template #default="{ row }">
            <el-tag size="small" :type="row.role === 'admin' ? 'danger' : row.role === 'editor' ? 'warning' : 'info'">
              {{ roleLabel(row.role) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="需改密" width="90">
          <template #default="{ row }">{{ row.must_change_pwd ? '是' : '—' }}</template>
        </el-table-column>
        <el-table-column prop="created_at" label="创建时间" width="170">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="300">
          <template #default="{ row }">
            <el-button size="small" text @click="openDialog(row)">编辑</el-button>
            <el-button size="small" text type="primary" @click="resetToken(row)">重置令牌</el-button>
            <el-button size="small" text :type="row.enabled ? 'warning' : 'success'" @click="toggleEnabled(row)">
              {{ row.enabled ? '禁用' : '启用' }}
            </el-button>
            <el-button size="small" text type="danger" :disabled="row.username === me" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 新建/编辑对话框 -->
    <el-dialog v-model="dialogVisible" :title="form.username && !isNew ? `编辑用户 ${form.username}` : '新建用户'" width="460">
      <el-form :model="form" label-width="90">
        <el-form-item label="用户名" required>
          <el-input v-model="form.username" :disabled="!isNew" placeholder="登录用户名" />
        </el-form-item>
        <el-form-item label="角色" required>
          <el-select v-model="form.role" style="width: 100%">
            <el-option label="管理员 (admin)" value="admin" />
            <el-option label="编辑者 (editor)" value="editor" />
            <el-option label="只读 (viewer)" value="viewer" />
          </el-select>
        </el-form-item>
        <el-form-item :label="isNew ? '初始密码' : '重置密码'">
          <el-input v-model="form.password" type="password" show-password :placeholder="isNew ? '至少 6 位' : '留空则不修改'" />
        </el-form-item>
        <el-form-item label="首次改密">
          <el-switch v-model="form.must_change_pwd" />
          <span style="margin-left: 8px; color: #909399; font-size: 12px">用户下次登录后必须修改密码</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" @click="save">保存</el-button>
      </template>
    </el-dialog>

    <!-- 重置令牌结果 -->
    <el-dialog v-model="tokenVisible" title="一次性重置令牌" width="480">
      <el-alert type="warning" :closable="false" show-icon title="令牌 30 分钟内有效、仅可使用一次。请通过安全渠道发给用户，用户在登录页「忘记密码」处使用。" />
      <el-input :model-value="token" readonly type="textarea" :rows="3" style="margin-top: 12px" />
      <template #footer>
        <el-button type="primary" @click="copyToken">复制</el-button>
        <el-button @click="tokenVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { listUsers, createUser, updateUser, deleteUser, createResetToken } from '../api.js'
import { auth } from '../auth.js'

const users = ref([])
const loading = ref(false)
const dialogVisible = ref(false)
const isNew = ref(true)
const form = ref({ username: '', role: 'viewer', password: '', must_change_pwd: true })
const tokenVisible = ref(false)
const token = ref('')
const me = auth.username

function roleLabel(r) {
  return { admin: '管理员', editor: '编辑者', viewer: '只读' }[r] || r
}

function fmtTime(ts) {
  if (!ts) return '—'
  return new Date(ts * 1000).toLocaleString('zh-CN')
}

async function load() {
  loading.value = true
  try {
    const r = await listUsers()
    users.value = r.users || []
  } finally {
    loading.value = false
  }
}

function openDialog(row) {
  isNew.value = !row
  form.value = row
    ? { username: row.username, role: row.role, password: '', must_change_pwd: !!row.must_change_pwd }
    : { username: '', role: 'viewer', password: '', must_change_pwd: true }
  dialogVisible.value = true
}

async function save() {
  try {
    if (isNew.value) {
      await createUser({ ...form.value, password: form.value.password })
      ElMessage.success('用户已创建')
    } else {
      const payload = { role: form.value.role, must_change_pwd: form.value.must_change_pwd }
      if (form.value.password) payload.password = form.value.password
      await updateUser(form.value.username, payload)
      ElMessage.success('已保存')
    }
    dialogVisible.value = false
    await load()
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '保存失败')
  }
}

async function toggleEnabled(row) {
  try {
    await updateUser(row.username, { enabled: !row.enabled })
    await load()
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '操作失败')
  }
}

async function remove(row) {
  try {
    await ElMessageBox.confirm(`确定删除用户「${row.username}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteUser(row.username)
    ElMessage.success('已删除')
    await load()
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '删除失败')
  }
}

async function resetToken(row) {
  try {
    const r = await createResetToken(row.username)
    token.value = r.token
    tokenVisible.value = true
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '生成失败')
  }
}

async function copyToken() {
  try {
    await navigator.clipboard.writeText(token.value)
    ElMessage.success('已复制')
  } catch {
    ElMessage.warning('请手动复制')
  }
}

onMounted(load)
</script>
