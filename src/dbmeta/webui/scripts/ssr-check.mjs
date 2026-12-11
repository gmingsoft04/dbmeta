// ssr-check — 前端「真实渲染」冒烟检查 (npm run check:ssr)
//
// 为什么需要它: 只搜 bundle 里的文案字符串 ≠ 页面能渲染 (本项目吃过亏: 菜单被构建脚本
// 覆盖后, 线上 bundle 里仍有旧字符串, 直到人工打开才发现)。本脚本用 Vue SSR 把页面
// 真渲染出来, 并在真实组件实例里驱动页面自己的数据加载/操作函数, 再断言渲染结果与
// 页面状态, 同时捕获一切 Vue / Element Plus 运行时告警 (告警 > 0 即失败)。
//
// 覆盖: 设置页(注册与邀请/邀请码管理: 结构渲染 + 过滤/生成/备注/停用/两类保存互不干扰)、
//       登录页(注册面板与 ?mode=register&code= 预填逻辑)、邀请页(公开访问/邀请码带入)、
//       路由守卫(viewer 访问 adminOnly 页被弹走、已登录访问邀请页不弹走)、侧边栏版本号。
// 已知限制: Element Plus 表格的列在客户端 onMounted 时才注册, SSR 渲染不出表格行,
//           所以表格「行级」数据逻辑改为直接断言页面的计算属性/函数 (filteredInviteCodes 等)。
//
// 用法: npm run check:ssr   (在 src/dbmeta/webui 下; 详细结果写 ssr.log, 摘要打到 stdout)
// 退出码: 0 = 全部通过且无告警; 1 = 有断言失败或有运行时告警
import { createServer } from 'vite'
import fs from 'node:fs'

try {
  fs.unlinkSync('ssr.log')
} catch {}
const log = (...a) => fs.appendFileSync('ssr.log', a.join(' ') + '\n')
setTimeout(() => {
  log('GLOBAL TIMEOUT 180s')
  process.exit(2)
}, 180_000).unref()

const ORIGIN = 'https://aigent.test'
const pass = []
const fail = []
const check = (name, cond) => (cond ? pass : fail).push(name)
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b)

// ---- 最小化的浏览器全局对象 (SPA 在 Node 里做 SSR) ----
globalThis.window = globalThis
globalThis.location = new URL(ORIGIN + '/webui/settings')
globalThis.location.replace = () => {}
globalThis.history = {
  pushState() {},
  replaceState() {},
  go() {},
  length: 1,
  state: { back: null, current: '/settings', forward: null, replaced: false, position: 0, scroll: null }
}
globalThis.addEventListener = () => {}
globalThis.removeEventListener = () => {}
globalThis.dispatchEvent = () => true
const ls = new Map()
globalThis.localStorage = {
  getItem: (k) => (ls.has(k) ? ls.get(k) : null),
  setItem: (k, v) => ls.set(k, String(v)),
  removeItem: (k) => ls.delete(k)
}
globalThis.sessionStorage = globalThis.localStorage
globalThis.document = {
  title: '',
  cookie: '',
  addEventListener() {},
  removeEventListener() {},
  querySelector: () => null,
  getElementById: () => null,
  createElement: () => ({
    style: {},
    setAttribute() {},
    appendChild() {},
    textContent: '',
    classList: { add() {}, remove() {} }
  }),
  head: { appendChild: (c) => c },
  body: { appendChild: (c) => c, style: {}, classList: { add() {}, remove() {} } },
  documentElement: { style: { setProperty() {} }, classList: { add() {}, remove() {} } }
}
if (!globalThis.navigator) globalThis.navigator = {}
globalThis.navigator.clipboard = { writeText: async () => {} }
globalThis.requestAnimationFrame = (cb) => setTimeout(cb, 0)
globalThis.getComputedStyle = () => ({ getPropertyValue: () => '' })

// ---- 收集 Vue / Element Plus 的运行时告警 ----
const warnings = []
const origWarn = console.warn
const origError = console.error
console.warn = (...args) => warnings.push(args.map(String).join(' '))
console.error = (...args) => warnings.push('[error] ' + args.map(String).join(' '))
process.on('unhandledRejection', (e) => warnings.push('[unhandledRejection] ' + (e && e.message)))

// ---- mock 后端 (有状态; 按 "METHOD path" 路由, 记录所有写请求) ----
const calls = []
const CODES = [
  {
    id: 3,
    code: 'BCDFG-HJK4M-NPQR7-ST9VW',
    note: '张三（市场部）',
    max_uses: 1,
    use_count: 0,
    used_by: [],
    created_by: 'admin',
    created_at: 1764489600,
    revoked: 0,
    active: true
  },
  {
    id: 2,
    code: 'WXYZ2-34567-89ABC-DEFGH',
    note: '',
    max_uses: 2,
    use_count: 2,
    used_by: ['u1', 'u2'],
    created_by: 'admin',
    created_at: 1764480000,
    revoked: 0,
    active: false
  },
  {
    id: 1,
    code: 'JKLMN-PQRST-VWXYZ2-34567',
    note: '疑似泄露，已停用',
    max_uses: 1,
    use_count: 0,
    used_by: [],
    created_by: 'admin',
    created_at: 1764400000,
    revoked: 1,
    active: false
  }
]
const db = { codes: CODES.map((c) => ({ ...c })), settingsPosts: [], puts: [], deletes: [], posts: [] }
const state = {
  registration: { enabled: true, mode: 'invite', invite_required: true, default_role: 'viewer' }
}
const handlers = {
  'GET /me': () => ({ authenticated: true, username: 'admin', role: 'admin', auth_enabled: true }),
  'GET /registration': () => state.registration,
  'GET /settings': () => ({
    registration_enabled: '1',
    registration_mode: 'invite',
    default_role: 'viewer',
    llm_provider: 'zhipu'
  }),
  'GET /connections': () => ({ connections: [] }),
  'GET /doctor': () => ({ db_ok: true, llm_ok: true }),
  'GET /mcp/servers': () => ({ servers: [] }),
  'GET /invite-codes': () => ({
    active: db.codes.filter((c) => c.active).length,
    codes: db.codes
  }),
  'POST /invite-codes': (body) => {
    db.posts.push(body)
    const created = Array.from({ length: body.count }, (_, i) => ({
      id: 100 + db.posts.length * 1000 + i,
      code: `GENER-ATED0${i}-CODES-0000${i}`,
      note: body.note,
      max_uses: body.max_uses,
      use_count: 0,
      used_by: [],
      created_by: 'admin',
      created_at: 1764500000,
      revoked: 0,
      active: true
    }))
    db.codes = [...created, ...db.codes]
    return { ok: true, codes: created }
  },
  'POST /settings': (body) => {
    db.settingsPosts.push(body)
    return { ok: true, saved: Object.keys(body), cleared: [] }
  },
  'GET /reports': () => ({ reports: [] }),
  'GET /databases': () => ({ databases: [] })
}
const mockAdapter = async (config) => {
  const method = String(config.method).toUpperCase()
  const url = String(config.url).split('?')[0]
  const body = config.data ? JSON.parse(config.data) : undefined
  calls.push(`${method} ${url}`)
  if (method === 'PUT' && url.startsWith('/invite-codes/')) {
    const code = decodeURIComponent(url.slice('/invite-codes/'.length))
    db.puts.push({ code, body })
    db.codes = db.codes.map((c) => (c.code === code ? { ...c, note: body.note } : c))
    return { data: { ok: true, code: db.codes.find((c) => c.code === code) }, status: 200, statusText: 'OK', headers: {}, config }
  }
  if (method === 'DELETE' && url.startsWith('/invite-codes/')) {
    const code = decodeURIComponent(url.slice('/invite-codes/'.length))
    db.deletes.push(code)
    db.codes = db.codes.map((c) => (c.code === code ? { ...c, revoked: 1, active: false } : c))
    return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }
  }
  const h = handlers[`${method} ${url}`]
  if (!h) {
    const err = new Error(`no mock for ${method} ${url}`)
    err.response = { status: 500, data: { error: err.message } }
    throw err
  }
  return { data: h(body), status: 200, statusText: 'OK', headers: {}, config }
}

const server = await createServer({
  server: { middlewareMode: true },
  appType: 'custom',
  logLevel: 'error',
  optimizeDeps: { noDiscovery: true, include: [] }
})

let exitCode = 1
let harnessError = null
try {
  const { createSSRApp, h } = await import('vue')
  const { renderToString } = await import('vue/server-renderer')
  const ElementPlus = (await import('element-plus')).default
  const { ElMessage, ElMessageBox } = await import('element-plus')
  const icons = await import('@element-plus/icons-vue')

  // api.js 的 axios 实例不导出: 在它被加载之前把 mock 适配器挂到全局 axios 默认值上
  // (axios.create 在创建时复制全局 defaults.adapter)
  const axios = (await import('axios')).default
  axios.defaults.adapter = mockAdapter
  await server.ssrLoadModule('/src/api.js')
  const { auth } = await server.ssrLoadModule('/src/auth.js')
  const { default: App } = await server.ssrLoadModule('/src/App.vue')
  const { default: router } = await server.ssrLoadModule('/src/router.js')
  const { default: SettingsView } = await server.ssrLoadModule('/src/views/SettingsView.vue')
  const { default: LoginView } = await server.ssrLoadModule('/src/views/LoginView.vue')
  const { default: InviteView } = await server.ssrLoadModule('/src/views/InviteView.vue')

  // 弹 toast / 确认框需要真实 DOM: 换成可断言的桩
  const toasts = []
  for (const k of ['success', 'warning', 'error', 'info']) ElMessage[k] = (m) => toasts.push(`${k}:${m}`)
  let nextPrompt = async () => ({ value: '' })
  let nextConfirm = async () => {}
  ElMessageBox.prompt = (...a) => nextPrompt(...a)
  ElMessageBox.confirm = (...a) => nextConfirm(...a)

  const text = (html) =>
    html
      .replace(/<style[\s\S]*?<\/style>/g, '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&amp;/g, '&')
      .replace(/&quot;/g, '"')
      .replace(/&#39;/g, "'")
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/\s+/g, ' ')

  async function setAuth(path, { loggedIn = true, role = 'admin' } = {}) {
    auth.ready = true
    auth.authEnabled = true
    auth.authenticated = loggedIn
    auth.username = loggedIn ? 'admin' : ''
    auth.role = role
    // 浏览器地址带 /webui 前缀; router.push 用路由路径 (history base 已是 /webui/)
    globalThis.location = new URL(ORIGIN + '/webui' + path)
    globalThis.location.replace = () => {}
    await router.push(path)
  }
  const makeApp = (root) => {
    const app = createSSRApp(root)
    for (const [k, c] of Object.entries(icons)) app.component(k, c)
    app.use(router)
    app.use(ElementPlus)
    return app
  }

  // A) 整页渲染 (含侧边栏布局). 页面自己的数据加载在 onMounted 里 (SSR 不执行),
  //    用 created 钩子把接口数据注入页面状态, 并留下状态引用供后续驱动页面的真实函数。
  //    注: Element Plus 表格的列在客户端 onMounted 时才注册, SSR 渲染不出表格行 (已知限制),
  //        所以表格行的数据逻辑改为直接断言页面的计算属性/函数。
  async function renderApp(path, opts, onCreated) {
    await setAuth(path, opts)
    const app = makeApp({ render: () => h(App) })
    app.mixin({
      created() {
        if (onCreated) onCreated(this.$.type, this.$.setupState)
      }
    })
    const html = await renderToString(app)
    return { html, text: text(html) }
  }

  // B) 页面级渲染: 先在真实组件实例里执行页面自己的 setup (useRoute/useRouter 需要注入环境),
  //    驱动它**真实的数据加载函数**, 再把同一份绑定交给探针组件用真实模板渲染 — 验证查询参数等交互逻辑。
  async function renderView(path, ViewComp, opts, drive) {
    await setAuth(path, opts)
    let bindings = null
    const Driver = {
      setup() {
        bindings = ViewComp.setup({}, { attrs: {}, slots: {}, emit() {}, expose() {} })
        return () => null
      }
    }
    await renderToString(makeApp(Driver))
    if (drive) await drive(bindings)
    const Probe = {
      setup: () => bindings,
      // SSR 编译的渲染函数签名: (_ctx, _push, _parent, _attrs, $props, $setup, $data, $options) — 全量转发
      ssrRender() {
        ViewComp.ssrRender(...arguments)
      }
    }
    const html = await renderToString(makeApp(Probe))
    return { html, text: text(html), bindings }
  }

  // ===== 1) 设置页: 注册卡片 + 邀请码管理 =====
  let st = null
  const s = await renderApp('/settings', {}, (type, setupState) => {
    if (type !== SettingsView) return
    st = setupState
    setupState.inviteCodes = db.codes
    setupState.inviteActive = 1
    setupState.inviteFilter = 'all'
    setupState.inviteLink = `${ORIGIN}/webui/invite`
    setupState.form.registration_enabled = true
    setupState.form.registration_mode = 'invite'
  })
  check('设置页: 拿到页面状态 (setupState 绑定数 > 50)', !!st && Object.keys(st).length > 50)
  for (const t of [
    '注册与邀请',
    '邀请码注册',
    '开放注册',
    '生成邀请码',
    '个有效',
    '98 bit',
    '复制邀请页链接',
    '保存注册设置',
    '邀请码注册：必须凭有效邀请码才能注册（当前 1 个有效）',
    '已用完',
    '已停用'
  ])
    check(`设置页渲染含「${t}」`, s.text.includes(t))
  check('设置页: 无残留手填邀请码输入', !s.text.includes('留空 = 不需要邀请码'))
  check(
    '设置页: 侧边栏菜单含 用户管理/记忆库/审计日志/设置',
    ['用户管理', '记忆库', '审计日志', '设置'].every((t) => s.text.includes(t))
  )
  // 侧边栏版本号与 pyproject 一致 (防止构建/合并把 App.vue 的版本弄丢)。
  // Docker 镜像构建的上下文只有 webui 目录、没有 pyproject.toml — 此时自动跳过。
  const pyprojectPath = '../../../pyproject.toml'
  if (fs.existsSync(pyprojectPath)) {
    const pkgVersion = fs.readFileSync(pyprojectPath, 'utf8').match(/version = "([^"]+)"/)[1]
    check('设置页: 侧边栏版本号与 pyproject 一致', s.text.includes('v' + pkgVersion))
  } else {
    log('版本号检查跳过: 当前目录树里没有 pyproject.toml (Docker 构建上下文)')
  }

  // --- 表格数据逻辑 (直接驱动页面真实的状态与函数) ---
  const codes = (f) => {
    st.inviteFilter = f
    return st.filteredInviteCodes.map((c) => c.code)
  }
  check('过滤「有效」只返回 1 个可用码', eq(codes('active'), ['BCDFG-HJK4M-NPQR7-ST9VW']))
  check('过滤「已用完」', eq(codes('used'), ['WXYZ2-34567-89ABC-DEFGH']))
  check('过滤「已停用」', eq(codes('revoked'), ['JKLMN-PQRST-VWXYZ2-34567']))
  check('过滤「全部」返回 3 个', codes('all').length === 3)
  check(
    '邀请链接格式正确 (码值原样, 不带转义)',
    st.codeLink(db.codes[0]) === `${ORIGIN}/webui/invite?code=BCDFG-HJK4M-NPQR7-ST9VW`
  )
  check('时间格式化', /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(st.fmtTime(1764489600)) && st.fmtTime(0) === '')

  // --- 生成邀请码 (真实函数 → mock POST → 刷新列表 → 结果框) ---
  st.openGenDialog()
  check('生成对话框默认值: 1 个 / 每个可用 1 次 / 无备注', st.genVisible === true && st.genForm.count === 1 && st.genForm.max_uses === 1 && st.genForm.note === '')
  st.genForm.count = 3
  st.genForm.max_uses = 1
  st.genForm.note = '市场部'
  await st.doGenerate()
  const lastPost = db.posts[db.posts.length - 1]
  check('生成: 提交给后端 {count:3, max_uses:1, note}', eq(lastPost, { count: 3, max_uses: 1, note: '市场部' }))
  check(
    '生成: 结果框给出 3 行邀请链接',
    st.genResultVisible === true && st.genResultLinks.split('\n').length === 3 && st.genResultLinks.split('\n')[0] === `${ORIGIN}/webui/invite?code=GENER-ATED00-CODES-00000`
  )
  check('生成: 对话框关闭、不处于提交中、列表刷新为 6 个', st.genVisible === false && st.generating === false && st.inviteCodes.length === 6 && st.inviteActive === 4)

  // --- 备注 / 停用 (经确认框桩 → mock PUT / DELETE → 刷新) ---
  nextPrompt = async () => ({ value: '李四' })
  await st.editNote(db.codes[0])
  check('备注: PUT {note}', db.puts.length === 1 && eq(db.puts[0], { code: 'GENER-ATED00-CODES-00000', body: { note: '李四' } }) && db.codes[0].note === '李四')
  nextConfirm = async () => {}
  await st.revokeCode(db.codes[0])
  check('停用: DELETE 该码并刷新 (有效数 4 → 3)', eq(db.deletes, ['GENER-ATED00-CODES-00000']) && st.inviteActive === 3)
  nextConfirm = async () => Promise.reject('cancel')
  await st.revokeCode(db.codes[1])
  check('停用: 用户取消则不发请求', db.deletes.length === 1)

  // --- 保存注册设置 / LLM 保存互不干扰 ---
  st.form.registration_enabled = true
  st.form.registration_mode = 'open'
  st.form.default_role = 'viewer'
  await st.saveRegistration()
  check(
    '保存注册设置: 发送 {registration_enabled:"1", registration_mode, default_role}',
    eq(db.settingsPosts.at(-1), { registration_enabled: '1', registration_mode: 'open', default_role: 'viewer' })
  )
  st.form.registration_enabled = false
  await st.saveRegistration()
  check('关闭注册: registration_enabled 发送空串 (= 删除该键)', eq(db.settingsPosts.at(-1), { registration_enabled: '', registration_mode: 'open', default_role: 'viewer' }))
  st.form.registration_enabled = true
  st.form.llm_provider = 'zhipu'
  st.form.zhipu_api_key = 'sk-llm-key'
  await st.save()
  const llmBody = db.settingsPosts.at(-1)
  check(
    '回归: LLM「保存」只提交 LLM 字段, 不夹带注册开关',
    llmBody.llm_provider === 'zhipu' && llmBody.zhipu_api_key === 'sk-llm-key' && !('registration_enabled' in llmBody) && !('registration_mode' in llmBody) && !('default_role' in llmBody)
  )

  // ===== 2) 登录页: 注册面板 (带邀请码预填) — 驱动真实的 loadRegistration() =====
  state.registration = { enabled: true, mode: 'invite', invite_required: true, default_role: 'viewer' }
  const l = await renderView('/login?mode=register&code=BCDFG-HJK4M-NPQR7-ST9VW', LoginView, { loggedIn: false }, (b) => b.loadRegistration())
  for (const t of ['注册并登录', '邀请码', '确认密码', '已有账号？返回登录', '请填写邀请人提供的邀请码'])
    check(`登录页(注册面板)渲染含「${t}」`, l.text.includes(t))
  // 邀请码模式按设计只提示「填写邀请码」; 「注册后默认角色」提示仅在开放注册时显示
  check('登录页(注册面板, 邀请码模式): 不显示角色提示', !l.text.includes('注册后默认角色'))
  // el-input 的值在客户端挂载后才写入原生 <input> (SSR 的 HTML 不含 value), 所以断言页面状态
  check('登录页(注册面板): 进入 register 模式且邀请码已预填', l.bindings.mode.value === 'register' && l.bindings.regForm.invite_code === 'BCDFG-HJK4M-NPQR7-ST9VW')
  check('登录页(注册面板): 表单已就绪 (未提交中, 无错误)', l.bindings.loading.value === false && l.bindings.error.value === '')
  check('登录页(注册面板): 没有登录表单的「忘记密码」', !l.text.includes('忘记密码'))

  // ===== 3) 登录页 (普通模式): 有注册入口; 注册关闭时无入口 =====
  const l2 = await renderView('/login', LoginView, { loggedIn: false }, (b) => b.loadRegistration())
  check('登录页(无参数)停在 login 模式', l2.bindings.mode.value === 'login')
  check('登录页渲染含「没有账号？注册」', l2.text.includes('没有账号？注册'))
  check('登录页渲染含「忘记密码」', l2.text.includes('忘记密码'))
  state.registration = { enabled: false, mode: 'invite', invite_required: true, default_role: 'viewer' }
  const l3 = await renderView('/login', LoginView, { loggedIn: false }, (b) => b.loadRegistration())
  check(
    '注册关闭: 登录页提示联系管理员且无注册按钮',
    l3.text.includes('未开放自助注册') && !l3.text.includes('没有账号？注册')
  )
  const l4 = await renderView('/login?mode=register', LoginView, { loggedIn: false }, (b) => b.loadRegistration())
  check('注册关闭: ?mode=register 不进入注册面板', !l4.text.includes('注册并登录') && l4.bindings.mode.value === 'login')
  state.registration = { enabled: true, mode: 'open', invite_required: false, default_role: 'viewer' }
  const l5 = await renderView('/login?mode=register', LoginView, { loggedIn: false }, (b) => b.loadRegistration())
  check(
    '开放注册: 注册面板不要求邀请码, 并提示注册后的默认角色',
    l5.text.includes('注册并登录') &&
      !l5.text.includes('请填写邀请人提供的邀请码') &&
      l5.text.includes('注册后默认角色：只读') &&
      l5.bindings.reg.value.invite_required === false
  )

  // ===== 4) 邀请页 (公开) — 驱动真实的 load() =====
  state.registration = { enabled: true, mode: 'invite', invite_required: true, default_role: 'editor' }
  const i1 = await renderView('/invite?code=BCDFG-HJK4M-NPQR7-ST9VW', InviteView, { loggedIn: false }, (b) => b.load())
  for (const t of [
    '你被邀请使用 dbmeta',
    '立即注册',
    '已带入邀请码',
    '注册默认角色：编辑者',
    '请向邀请人索取邀请码',
    '问库对话',
    '一键体检',
    '只读安全',
    '已有账号？去登录'
  ])
    check(`邀请页渲染含「${t}」`, i1.text.includes(t))
  // goRegister() 读取的是「调用时刻」的路由 (route.query.code), 所以必须在该页面对应的路由下立即调用。
  // router 是全局单例: 临时桩掉 push, 用完恢复。
  const clickRegister = (page) => {
    const origPush = router.push
    const pushes = []
    router.push = (r) => pushes.push(r)
    try {
      page.bindings.goRegister()
    } finally {
      router.push = origPush
    }
    return pushes
  }
  const i1pushes = clickRegister(i1)
  const i2 = await renderView('/invite', InviteView, { loggedIn: false }, (b) => b.load())
  check('邀请页(无 code): 不显示「已带入邀请码」', !i2.text.includes('已带入邀请码') && i2.text.includes('立即注册') && i2.bindings.preFilledCode.value === false)
  const i2pushes = clickRegister(i2)
  check(
    '邀请页: 「立即注册」带上邀请码跳到注册面板',
    eq(i1pushes, [{ path: '/login', query: { mode: 'register', code: 'BCDFG-HJK4M-NPQR7-ST9VW' } }])
  )
  check('邀请页(无 code): 「立即注册」不带 code 参数', eq(i2pushes, [{ path: '/login', query: { mode: 'register' } }]))
  const i3 = await renderView('/invite', InviteView, { loggedIn: true, role: 'admin' }, (b) => b.load())
  check('邀请页: 已登录用户仍可查看 (守卫不弹走)', i3.text.includes('你被邀请使用 dbmeta'))
  state.registration = { enabled: false, mode: 'invite', invite_required: false, default_role: 'viewer' }
  const i4 = await renderView('/invite', InviteView, { loggedIn: false }, (b) => b.load())
  check(
    '邀请页(注册关闭): 提示联系管理员且无「立即注册」',
    i4.text.includes('当前未开放自助注册') && !i4.text.includes('立即注册')
  )

  // ===== 5) 非 admin 访问设置页被路由守卫弹回 =====
  const g = await renderApp('/settings', { loggedIn: true, role: 'viewer' })
  check('viewer 访问 /settings 被重定向 (不渲染邀请码管理)', !g.text.includes('生成邀请码'))

  log('接口调用:', [...new Set(calls)].join(' | '))
  exitCode = 0
} catch (e) {
  harnessError = (e && e.stack) || String(e)
  log('HARNESS ERROR:', harnessError)
} finally {
  // 不 await server.close() (Windows 下 watcher 关闭可能挂起); 进程马上退出
  server.close().catch(() => {})
  console.warn = origWarn
  console.error = origError
}

const summary = [`通过 ${pass.length} / 失败 ${fail.length}`]
for (const f of fail) summary.push('  FAIL ' + f)
if (harnessError) summary.push('  HARNESS ERROR (详见 ssr.log): ' + harnessError.slice(0, 600))
const meaningful = warnings.filter((w) => !/ExperimentalWarning/.test(w))
summary.push(`Vue/组件运行时告警 ${meaningful.length} 条`)
for (const w of [...new Set(meaningful)].slice(0, 20)) summary.push('  - ' + w.slice(0, 400))
log('\n' + summary.join('\n'))
// 摘要同时打到 stdout (CI 控制台可见; 详细过程在 ssr.log)
console.log(summary.join('\n'))
process.exit(fail.length || meaningful.length ? 1 : exitCode)
