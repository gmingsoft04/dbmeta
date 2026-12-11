<template>
  <div>
    <div class="page-header">
      <div>
        <h2>设置</h2>
        <p class="desc">管理数据库连接（可配多个 MySQL / PostgreSQL）与 LLM provider</p>
      </div>
    </div>

    <el-card>
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>数据库连接</span>
          <el-button type="primary" size="small" @click="openConnDialog()">新增连接</el-button>
        </div>
      </template>
      <el-table
        :data="connections"
        size="small"
        empty-text="还没有连接 — 点击右上角「新增连接」"
      >
        <el-table-column prop="name" label="名称" width="150" />
        <el-table-column label="类型" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="row.db_type === 'mysql' ? 'primary' : 'success'">
              {{ row.db_type }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="地址" min-width="180">
          <template #default="{ row }">{{ row.host }}:{{ row.port }}</template>
        </el-table-column>
        <el-table-column prop="user" label="用户" width="120" />
        <el-table-column label="操作" width="200">
          <template #default="{ row }">
            <el-button size="small" text :loading="testingId === row.id" @click="testConn(row)">
              测试
            </el-button>
            <el-button size="small" text @click="openConnDialog(row)">编辑</el-button>
            <el-button size="small" text type="danger" @click="removeConn(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card style="margin-top: 12px">
      <template #header>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>
            MCP 工具服务
            <span style="color: #909399; font-size: 12px; margin-left: 8px">
              挂载后，问库对话与体检专家可调用这些外部工具（stdio transport）
            </span>
          </span>
          <el-button type="primary" size="small" @click="openMcpDialog()">新增 MCP</el-button>
        </div>
      </template>
      <el-table
        :data="mcpServers"
        size="small"
        empty-text="还没有 MCP 服务 — 点击右上角「新增 MCP」"
      >
        <el-table-column prop="name" label="名称" width="140" />
        <el-table-column label="命令" min-width="260">
          <template #default="{ row }">
            <code>{{ row.command }} {{ (row.args || []).join(' ') }}</code>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.enabled ? 'success' : 'info'">
              {{ row.enabled ? '启用' : '停用' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="200">
          <template #default="{ row }">
            <el-button size="small" text :loading="testingMcpId === row.id" @click="testMcp(row)">
              测试
            </el-button>
            <el-button size="small" text @click="openMcpDialog(row)">编辑</el-button>
            <el-button size="small" text type="danger" @click="removeMcp(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 注册与邀请 (由运行时配置开关控制, 登录页/邀请页据此显示注册入口) -->
    <el-card style="margin-top: 12px">
      <template #header>
        <span>
          注册与邀请
          <span style="color: #909399; font-size: 12px; margin-left: 8px">
            控制登录页是否显示「注册」、邀请页是否引导注册
          </span>
        </span>
      </template>
      <el-form :inline="true" label-width="110">
        <el-form-item label="开放自助注册">
          <el-switch v-model="form.registration_enabled" />
          <span style="margin-left: 8px; color: #909399; font-size: 12px">
            {{ form.registration_enabled ? '已开启' : '已关闭 (仅管理员创建账号)' }}
          </span>
        </el-form-item>
        <el-form-item label="注册方式">
          <el-radio-group v-model="form.registration_mode" :disabled="!form.registration_enabled">
            <el-radio-button value="invite">邀请码注册</el-radio-button>
            <el-radio-button value="open">开放注册</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="注册默认角色">
          <el-select v-model="form.default_role" style="width: 180px" :disabled="!form.registration_enabled">
            <el-option label="只读 (viewer)" value="viewer" />
            <el-option label="编辑者 (editor)" value="editor" />
            <el-option label="管理员 (admin)" value="admin" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="saveRegistration">保存注册设置</el-button>
          <el-button v-if="form.registration_enabled" @click="copyInviteLink">复制邀请页链接</el-button>
        </el-form-item>
      </el-form>
      <el-alert
        v-if="form.registration_enabled"
        :type="form.registration_mode === 'invite' ? 'warning' : 'info'"
        :closable="false"
        show-icon
        :title="modeHint"
      />

      <el-divider style="margin: 14px 0" />

      <!-- 邀请码管理: 一律由系统随机生成 (≈98 bit 熵), 不提供手填 — 防止被猜 -->
      <div class="invite-toolbar">
        <span class="invite-title">
          邀请码
          <el-tag size="small" type="success" effect="plain" style="margin-left: 6px">
            {{ inviteActive }} 个有效
          </el-tag>
        </span>
        <el-radio-group v-model="inviteFilter" size="small" style="margin-left: 16px">
          <el-radio-button value="active">有效</el-radio-button>
          <el-radio-button value="all">全部</el-radio-button>
          <el-radio-button value="used">已用完</el-radio-button>
          <el-radio-button value="revoked">已停用</el-radio-button>
        </el-radio-group>
        <el-button type="primary" size="small" style="margin-left: auto" @click="openGenDialog">
          生成邀请码
        </el-button>
      </div>
      <div class="invite-help">
        邀请码由系统随机生成（20 位，约 98 bit 熵），无法被猜出；每个邀请码默认只能使用一次，可随时停用。
        点击「复制链接」发给对方，对方打开链接即可注册（邀请码自动带入）。
      </div>
      <el-table
        :data="filteredInviteCodes"
        size="small"
        border
        stripe
        empty-text="还没有邀请码，点击右上角「生成邀请码」"
      >
        <el-table-column label="邀请码" min-width="230">
          <template #default="{ row }">
            <code class="invite-code">{{ row.code }}</code>
          </template>
        </el-table-column>
        <el-table-column label="备注 (分配给谁)" min-width="150">
          <template #default="{ row }">
            <span v-if="row.note">{{ row.note }}</span>
            <span v-else style="color: #c0c4cc">未分配</span>
          </template>
        </el-table-column>
        <el-table-column label="使用" min-width="150">
          <template #default="{ row }">
            {{ row.use_count }} / {{ row.max_uses }}
            <div v-if="row.used_by && row.used_by.length" style="color: #909399; font-size: 12px">
              {{ row.used_by.join('、') }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag v-if="row.revoked" type="info" size="small">已停用</el-tag>
            <el-tag v-else-if="!row.active" type="warning" size="small">已用完</el-tag>
            <el-tag v-else type="success" size="small">有效</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="创建" width="175">
          <template #default="{ row }">
            <span style="color: #909399; font-size: 12px">
              {{ fmtTime(row.created_at) }} · {{ row.created_by }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="225" fixed="right">
          <template #default="{ row }">
            <el-button
              size="small"
              text
              type="primary"
              :disabled="!row.active"
              @click="copyCodeLink(row)"
            >
              复制链接
            </el-button>
            <el-button size="small" text @click="editNote(row)">备注</el-button>
            <el-button v-if="!row.revoked" size="small" text type="danger" @click="revokeCode(row)">
              停用
            </el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 生成邀请码 -->
    <el-dialog v-model="genVisible" title="生成邀请码" width="460">
      <el-form :model="genForm" label-width="120">
        <el-form-item label="生成数量">
          <el-input-number v-model="genForm.count" :min="1" :max="100" />
          <span class="dialog-hint">一次最多 100 个</span>
        </el-form-item>
        <el-form-item label="每个可用次数">
          <el-input-number v-model="genForm.max_uses" :min="1" :max="1000" />
          <span class="dialog-hint">默认 1，即一人一码</span>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="genForm.note" maxlength="100" placeholder="选填，如：市场部 / 张三" />
        </el-form-item>
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="邀请码由系统随机生成，无法被猜出；生成后请在列表中复制链接分发。"
        />
      </el-form>
      <template #footer>
        <el-button @click="genVisible = false">取消</el-button>
        <el-button type="primary" :loading="generating" @click="doGenerate">生成</el-button>
      </template>
    </el-dialog>

    <!-- 生成结果: 集中复制 -->
    <el-dialog v-model="genResultVisible" title="已生成邀请码" width="640">
      <p class="dialog-hint">每行一个邀请链接，复制后分发给对应的人（之后也可在列表里逐个复制）：</p>
      <el-input :model-value="genResultLinks" type="textarea" :rows="8" readonly />
      <template #footer>
        <el-button @click="genResultVisible = false">关闭</el-button>
        <el-button type="primary" @click="copyText(genResultLinks, '已复制全部邀请链接')">
          复制全部链接
        </el-button>
      </template>
    </el-dialog>

    <el-row :gutter="16" style="margin-top: 12px">
      <el-col :span="12">
        <el-card>
          <template #header>LLM Provider</template>
          <el-form :model="form" label-width="120">
            <el-form-item label="默认 Provider">
              <el-select v-model="form.llm_provider" style="width: 100%" @change="onProviderChange">
                <el-option label="auto (自动选可用)" value="auto" />
                <el-option label="zhipu (智谱订阅)" value="zhipu" />
                <el-option label="openai" value="openai" />
                <el-option label="deepseek" value="deepseek" />
                <el-option label="minimax (TokenPlan订阅)" value="minimax" />
                <el-option label="ollama (本地)" value="ollama" />
              </el-select>
            </el-form-item>
            <el-form-item v-for="p in providerMeta" :key="p.id" :label="p.label">
              <div style="display: flex; gap: 6px; width: 100%">
                <el-input
                  v-if="p.keyField"
                  v-model="form[p.keyField]"
                  type="password"
                  show-password
                  :placeholder="p.placeholder"
                  style="width: 52%"
                />
                <el-input
                  v-if="p.urlField"
                  v-model="form[p.urlField]"
                  :placeholder="p.urlPlaceholder"
                  style="width: 52%"
                />
                <el-select
                  v-model="form[p.modelField]"
                  filterable
                  allow-create
                  default-first-option
                  placeholder="刷新获取模型列表 / 手动输入"
                  style="flex: 1"
                >
                  <el-option v-for="m in modelsMap[p.id] || []" :key="m" :label="m" :value="m" />
                </el-select>
                <el-button
                  :loading="fetchingModels === p.id"
                  title="从服务商获取模型列表"
                  @click="fetchModels(p.id)"
                >
                  刷新
                </el-button>
              </div>
            </el-form-item>
            <el-form-item>
              <el-alert
                type="info"
                :closable="false"
                title="留空 = 清除该配置。auto 模式只会选择已完整配置 (key + base_url + model) 的 provider。模型列表由「刷新」从服务商实时拉取。"
              />
            </el-form-item>
            <el-form-item>
              <el-button type="primary" @click="save">保存</el-button>
              <el-button @click="load">重置</el-button>
            </el-form-item>
          </el-form>
        </el-card>
      </el-col>

      <el-col :span="12">
        <el-card>
          <template #header>当前连接状态</template>
          <div v-if="doctorInfo">
            <el-descriptions :column="3" border>
              <el-descriptions-item label="DB 类型">{{ doctorInfo.db_type || '—' }}</el-descriptions-item>
              <el-descriptions-item label="主机">{{ doctorInfo.host || '—' }}:{{ doctorInfo.port || '—' }}</el-descriptions-item>
              <el-descriptions-item label="版本">{{ doctorInfo.version || '—' }}</el-descriptions-item>
              <el-descriptions-item label="状态">
                <el-tag v-if="doctorInfo.db_ok" type="success">OK</el-tag>
                <el-tag v-else type="danger">FAIL</el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="LLM">
                <el-tag v-if="doctorInfo.llm_ok" type="success">{{ doctorInfo.llm_url }}</el-tag>
                <el-tag v-else type="danger">FAIL</el-tag>
              </el-descriptions-item>
              <el-descriptions-item label="专家数量">{{ doctorInfo.experts_count }}</el-descriptions-item>
            </el-descriptions>
            <el-alert
              v-if="doctorInfo.db_error"
              type="error"
              :title="'DB 连接错误 (默认环境变量实例)'"
              :description="doctorInfo.db_error"
              style="margin-top: 12px"
            />
            <el-alert
              v-if="doctorInfo.llm_error"
              type="error"
              :title="'LLM 错误'"
              :description="doctorInfo.llm_error"
              style="margin-top: 12px"
            />
            <p class="desc" style="margin-top: 8px">
              这里显示的是默认环境变量实例的连通性；各连接实例请用上方列表的「测试」按钮。
            </p>
          </div>
          <el-button v-else @click="loadDoctor" :loading="doctoring">运行 doctor</el-button>
        </el-card>
      </el-col>
    </el-row>

    <!-- 连接编辑对话框 -->
    <el-dialog v-model="connDialogVisible" :title="connForm.id ? '编辑连接' : '新增连接'" width="480">
      <el-form :model="connForm" label-width="100">
        <el-form-item label="名称" required>
          <el-input v-model="connForm.name" placeholder="如: 生产MySQL / 测试PG" />
        </el-form-item>
        <el-form-item label="类型" required>
          <el-radio-group v-model="connForm.db_type">
            <el-radio value="mysql">MySQL / MariaDB</el-radio>
            <el-radio value="postgres">PostgreSQL</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="主机" required>
          <el-input v-model="connForm.host" placeholder="db.example.com" />
        </el-form-item>
        <el-form-item label="端口" required>
          <el-input-number v-model="connForm.port" :min="1" :max="65535" />
        </el-form-item>
        <el-form-item label="用户名">
          <el-input v-model="connForm.user" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="connForm.password" type="password" show-password />
        </el-form-item>
        <el-form-item v-if="connForm.db_type === 'postgres'" label="默认库">
          <el-input v-model="connForm.database" placeholder="postgres" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="connDialogVisible = false">取消</el-button>
        <el-button :loading="testingForm" @click="testConnForm">测试连接</el-button>
        <el-button type="primary" @click="saveConn">保存</el-button>
      </template>
    </el-dialog>
    <!-- MCP 服务编辑对话框 -->
    <el-dialog v-model="mcpDialogVisible" :title="mcpForm.id ? '编辑 MCP 服务' : '新增 MCP 服务'" width="520">
      <el-form :model="mcpForm" label-width="100">
        <el-form-item label="名称" required>
          <el-input v-model="mcpForm.name" placeholder="如: 内部知识库 / 文件检索" />
        </el-form-item>
        <el-form-item label="命令" required>
          <el-input v-model="mcpForm.command" placeholder="如: python / npx / uvx" />
        </el-form-item>
        <el-form-item label="参数">
          <el-input
            v-model="mcpForm.argsText"
            type="textarea"
            :rows="3"
            placeholder="每行一个参数，如：&#10;-m&#10;my_mcp_server"
          />
        </el-form-item>
        <el-form-item label="环境变量">
          <el-input
            v-model="mcpForm.envText"
            type="textarea"
            :rows="2"
            placeholder='JSON，如 {"API_KEY": "xxx"}'
          />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="mcpForm.enabled" />
        </el-form-item>
        <el-form-item>
          <el-alert
            type="info"
            :closable="false"
            title="MCP 服务以 stdio 方式由 dbmeta 进程拉起（每次对话启动一次，用完关闭）。命令与参数由服务端执行，仅管理员可配置。"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="mcpDialogVisible = false">取消</el-button>
        <el-button :loading="testingMcpForm" @click="testMcpForm2">测试连接</el-button>
        <el-button type="primary" @click="saveMcp">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  getSettings,
  updateSettings,
  doctor,
  listConnections,
  saveConnection,
  deleteConnection,
  testConnection,
  llmModels,
  listMcpServers,
  saveMcpServer,
  deleteMcpServer,
  testMcpServer,
  listInviteCodes,
  generateInviteCodes,
  updateInviteCode,
  revokeInviteCode
} from '../api.js'

// 每个 provider 一行: Key + 模型下拉 + 刷新
const providerMeta = [
  { id: 'zhipu', label: '智谱', keyField: 'zhipu_api_key', modelField: 'zhipu_model', placeholder: 'Coding Plan 的纯 Key' },
  { id: 'openai', label: 'OpenAI', keyField: 'openai_api_key', modelField: 'openai_model', placeholder: 'sk-...（纯 Key）' },
  { id: 'deepseek', label: 'DeepSeek', keyField: 'deepseek_api_key', modelField: 'deepseek_model', placeholder: 'sk-...（纯 Key）' },
  { id: 'minimax', label: 'MiniMax', keyField: 'minimax_api_key', modelField: 'minimax_model', placeholder: 'TokenPlan 订阅的纯 Key' },
  { id: 'ollama', label: 'Ollama', urlField: 'ollama_base_url', urlPlaceholder: 'http://localhost:11434/v1（不用请留空）', modelField: 'ollama_model' }
]

const form = ref({
  llm_provider: 'auto',
  zhipu_api_key: '', zhipu_model: '',
  openai_api_key: '', openai_model: '',
  deepseek_api_key: '', deepseek_model: '',
  minimax_api_key: '', minimax_model: '',
  ollama_base_url: '', ollama_model: '',
  registration_enabled: false, registration_mode: 'invite', default_role: 'viewer'
})
const connections = ref([])
const inviteLink = ref('')
// 邀请码管理 (码值由后端随机生成, 前端不提供手填)
const inviteCodes = ref([])
const inviteActive = ref(0)
const inviteFilter = ref('active')
const genVisible = ref(false)
const generating = ref(false)
const genForm = reactive({ count: 1, max_uses: 1, note: '' })
const genResultVisible = ref(false)
const genResultLinks = ref('')
const modeHint = computed(() =>
  form.value.registration_mode === 'invite'
    ? `邀请码注册：必须凭有效邀请码才能注册（当前 ${inviteActive.value} 个有效）。没有有效邀请码时无人能注册。`
    : '开放注册：任何能访问本系统的人都可以直接注册，无需邀请码。请确认默认角色为只读 (viewer)。'
)
const filteredInviteCodes = computed(() => {
  const f = inviteFilter.value
  if (f === 'active') return inviteCodes.value.filter((c) => c.active)
  if (f === 'used') return inviteCodes.value.filter((c) => !c.revoked && !c.active)
  if (f === 'revoked') return inviteCodes.value.filter((c) => c.revoked)
  return inviteCodes.value
})
const doctorInfo = ref(null)
const doctoring = ref(false)
const testingId = ref('')
const testingForm = ref(false)
const connDialogVisible = ref(false)
const connForm = ref({})
const modelsMap = ref({})
const fetchingModels = ref('')
const mcpServers = ref([])
const mcpDialogVisible = ref(false)
const mcpForm = ref({})
const testingMcpId = ref('')
const testingMcpForm = ref(false)

// ===== MCP 服务管理 =====
function blankMcp() {
  return { id: '', name: '', command: '', argsText: '', envText: '', enabled: true }
}

async function loadMcpServers() {
  try {
    const r = await listMcpServers()
    mcpServers.value = r.servers || []
  } catch {}
}

function openMcpDialog(row) {
  mcpForm.value = row
    ? {
        id: row.id,
        name: row.name,
        command: row.command,
        argsText: (row.args || []).join('\n'),
        envText: row.env && Object.keys(row.env).length ? JSON.stringify(row.env) : '',
        enabled: row.enabled !== false
      }
    : blankMcp()
  mcpDialogVisible.value = true
}

function mcpPayload() {
  let env = {}
  if (mcpForm.value.envText.trim()) {
    try {
      env = JSON.parse(mcpForm.value.envText)
    } catch (e) {
      throw new Error('环境变量必须是合法 JSON')
    }
  }
  return {
    id: mcpForm.value.id,
    name: mcpForm.value.name.trim(),
    command: mcpForm.value.command.trim(),
    args: mcpForm.value.argsText.split('\n').map(s => s.trim()).filter(Boolean),
    env,
    enabled: mcpForm.value.enabled !== false
  }
}

async function saveMcp() {
  try {
    const payload = mcpPayload()
    await saveMcpServer(payload)
    ElMessage.success('MCP 服务已保存')
    mcpDialogVisible.value = false
    await loadMcpServers()
  } catch (e) {
    ElMessage.error(e.message || '保存失败')
  }
}

async function removeMcp(row) {
  try {
    await ElMessageBox.confirm(`确定删除 MCP 服务「${row.name}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteMcpServer(row.id)
    ElMessage.success('已删除')
    await loadMcpServers()
  } catch {}
}

async function testMcp(row) {
  testingMcpId.value = row.id
  try {
    const r = await testMcpServer({
      name: row.name,
      command: row.command,
      args: row.args || [],
      env: row.env || {}
    })
    if (r.ok) {
      ElMessage.success(
        `握手成功，发现 ${r.tools.length} 个工具：${r.tools.map(t => t.name).join(', ').slice(0, 120)}`
      )
    } else {
      ElMessage.error(`握手失败: ${r.error || '未知错误'}`)
    }
  } catch {
  } finally {
    testingMcpId.value = ''
  }
}

async function testMcpForm2() {
  testingMcpForm.value = true
  try {
    const payload = mcpPayload()
    const r = await testMcpServer(payload)
    if (r.ok) {
      ElMessage.success(
        `握手成功，发现 ${r.tools.length} 个工具：${r.tools.map(t => t.name).join(', ').slice(0, 120)}`
      )
    } else {
      ElMessage.error(`握手失败: ${r.error || '未知错误'}`)
    }
  } catch (e) {
    ElMessage.error(e.message || '测试失败')
  } finally {
    testingMcpForm.value = false
  }
}

function blankConn() {
  return { id: '', name: '', db_type: 'mysql', host: '', port: 3306, user: 'root', password: '', database: '' }
}

async function loadConnections() {
  try {
    const r = await listConnections()
    connections.value = r.connections || []
  } catch {}
}

function openConnDialog(row) {
  connForm.value = row ? { ...row } : blankConn()
  connDialogVisible.value = true
}

async function saveConn() {
  try {
    await saveConnection(connForm.value)
    ElMessage.success('连接已保存')
    connDialogVisible.value = false
    await loadConnections()
  } catch {}
}

async function removeConn(row) {
  try {
    await ElMessageBox.confirm(`确定删除连接「${row.name}」？`, '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    await deleteConnection(row.id)
    ElMessage.success('已删除')
    await loadConnections()
  } catch {}
}

async function testConn(row) {
  testingId.value = row.id
  try {
    const r = await testConnection(row)
    if (r.ok) {
      ElMessage.success(`「${row.name}」连接成功 ${r.version || ''}`)
    } else {
      ElMessage.error(`「${row.name}」连接失败: ${r.error || '未知错误'}`)
    }
  } catch {
  } finally {
    testingId.value = ''
  }
}

async function testConnForm() {
  testingForm.value = true
  try {
    const r = await testConnection(connForm.value)
    if (r.ok) {
      ElMessage.success(`连接成功 ${r.version || ''}`)
    } else {
      ElMessage.error(`连接失败: ${r.error || '未知错误'}`)
    }
  } catch {
  } finally {
    testingForm.value = false
  }
}

// 从服务商实时拉取模型列表, 填充对应下拉框
async function fetchModels(provider) {
  if (!provider || provider === 'auto') return
  const meta = providerMeta.find(p => p.id === provider)
  const key = meta?.keyField ? (form.value[meta.keyField] || '').trim() : ''
  fetchingModels.value = provider
  try {
    const r = await llmModels({ provider, api_key: key })
    modelsMap.value = { ...modelsMap.value, [provider]: r.models || [] }
    if (!r.models?.length) {
      ElMessage.warning('该 Provider 未返回模型列表，可手动输入模型名')
    }
  } catch {
    // api.js 拦截器已提示
  } finally {
    fetchingModels.value = ''
  }
}

// 切换默认 provider 时自动拉一次模型列表 (key 已填的前提下)
function onProviderChange(p) {
  if (p && p !== 'auto') fetchModels(p)
}

async function load() {
  try {
    const s = await getSettings()
    Object.assign(form.value, s)
    // 注册开关存的是字符串 ("1"/"true" 等), 转为布尔给开关组件
    form.value.registration_enabled = ['1', 'true', 'yes', 'on'].includes(
      String(s.registration_enabled || '').trim().toLowerCase()
    )
    form.value.registration_mode = s.registration_mode === 'open' ? 'open' : 'invite'
    form.value.default_role = s.default_role || 'viewer'
    inviteLink.value = `${window.location.origin}/webui/invite`
  } catch (e) {
    // 没保存过用 defaults
  }
}

async function save() {
  try {
    // 只提交 LLM 配置; 注册开关由「保存注册设置」单独保存, 避免两个卡片互相覆盖
    const { registration_enabled, registration_mode, default_role, ...llm } = form.value
    await updateSettings(llm)
    ElMessage.success('已保存，立即生效（无需重启）')
  } catch (e) {}
}

// ===== 注册与邀请 =====
async function saveRegistration() {
  try {
    await updateSettings({
      registration_enabled: form.value.registration_enabled ? '1' : '',
      registration_mode: form.value.registration_mode === 'open' ? 'open' : 'invite',
      default_role: form.value.default_role || 'viewer'
    })
    ElMessage.success('注册设置已保存，立即生效')
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '保存失败')
  }
}

async function copyText(text, okMsg) {
  try {
    await navigator.clipboard.writeText(text)
    ElMessage.success(okMsg)
  } catch {
    ElMessage.warning('浏览器不允许自动复制，请手动选择文本复制')
  }
}

function codeLink(row) {
  return `${inviteLink.value}?code=${encodeURIComponent(row.code)}`
}

// 不带邀请码的邀请页链接 (开放注册时用; 邀请码注册请用列表里的「复制链接」)
function copyInviteLink() {
  copyText(inviteLink.value, '已复制邀请页链接: ' + inviteLink.value)
}

function copyCodeLink(row) {
  copyText(codeLink(row), '已复制邀请链接')
}

async function loadInviteCodes() {
  try {
    const r = await listInviteCodes()
    inviteCodes.value = r.codes || []
    inviteActive.value = r.active || 0
  } catch (e) {
    inviteCodes.value = []
    inviteActive.value = 0
  }
}

function openGenDialog() {
  genForm.count = 1
  genForm.max_uses = 1
  genForm.note = ''
  genVisible.value = true
}

async function doGenerate() {
  generating.value = true
  try {
    const r = await generateInviteCodes({
      count: genForm.count,
      max_uses: genForm.max_uses,
      note: genForm.note.trim()
    })
    genVisible.value = false
    genResultLinks.value = (r.codes || []).map(codeLink).join('\n')
    genResultVisible.value = true
    inviteFilter.value = 'all'
    await loadInviteCodes()
  } catch (e) {
    ElMessage.error(e.response?.data?.error || '生成失败')
  } finally {
    generating.value = false
  }
}

async function editNote(row) {
  try {
    const { value } = await ElMessageBox.prompt('备注用于标记这个邀请码分配给了谁', '编辑备注', {
      inputValue: row.note || '',
      inputPlaceholder: '如：张三 / 市场部',
      inputValidator: (v) => (v ?? '').length <= 100 || '最多 100 字'
    })
    await updateInviteCode(row.code, { note: (value || '').trim() })
    await loadInviteCodes()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.response?.data?.error || '保存失败')
  }
}

async function revokeCode(row) {
  try {
    await ElMessageBox.confirm(`停用后该邀请码立即失效且不可恢复，确定停用？`, '停用邀请码', {
      type: 'warning'
    })
    await revokeInviteCode(row.code)
    await loadInviteCodes()
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.response?.data?.error || '停用失败')
  }
}

function fmtTime(ts) {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

async function loadDoctor() {
  doctoring.value = true
  try {
    doctorInfo.value = await doctor()
  } finally {
    doctoring.value = false
  }
}

onMounted(async () => {
  await Promise.all([load(), loadConnections(), loadDoctor(), loadMcpServers(), loadInviteCodes()])
  // 默认 provider 的模型列表自动拉取
  if (form.value.llm_provider && form.value.llm_provider !== 'auto') {
    fetchModels(form.value.llm_provider)
  }
})
</script>

<style scoped>
.invite-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.invite-title {
  font-size: 14px;
  font-weight: 600;
}
.invite-help {
  margin: 6px 0 10px;
  color: #909399;
  font-size: 12px;
  line-height: 1.6;
}
.invite-code {
  font-family: 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace;
  font-size: 13px;
  letter-spacing: 0.3px;
}
.dialog-hint {
  margin-left: 10px;
  color: #909399;
  font-size: 12px;
}
</style>
