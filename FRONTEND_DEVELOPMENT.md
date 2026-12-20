# Easy Hub 前端开发文档

> 面向后续前端维护者 / 公司 AI。系统结构与数据模型见 [`ARCHITECTURE.md`](./ARCHITECTURE.md)，后端开发见 [`BACKEND_DEVELOPMENT.md`](./BACKEND_DEVELOPMENT.md)，生产部署见 [`PRODUCTION_DEPLOYMENT.md`](./PRODUCTION_DEPLOYMENT.md)。

---

## 1. 快速开始

### 1.1 环境

- Node.js 22.18+（当前项目使用 Vite 7 / Vue 3.5 / TypeScript 5.9）。
- 后端已启动：`http://127.0.0.1:8000`。

```powershell
cd F:\Project\EasyHub
npm ci
```

### 1.2 三种运行模式

| 命令 | 模式 | 数据来源 | 用途 |
|---|---|---|---|
| `npm run dev` | 默认 | `src/data.ts` + localStorage | UI 评审/演示 |
| `npm run dev:api` | `api-dev` | 真实 `/api/v1`，Vite 代理 8000 | 前后端联调 |
| `npm run build` | 默认 | 演示 | 单文件演示版 |
| `npm run build:api` | `api` | 根路径 API | 生产根路径 |
| `npm run build:deploy` | `deploy` | 子路径 `/easyhub/api/v1` | 测试环境子路径 |

`dev:api` 默认 5173；如被占用 Vite 会换端口，以终端输出为准。

### 1.3 测试/构建

```powershell
npm run check         # vue-tsc 类型检查
npm test              # Node 规则测试（access/catalog/dashboard/model/...）
npm run build         # 演示单文件
npm run build:api     # 生产根路径单文件
npm run build:deploy  # 子路径部署单文件
```

输出：`dist/index.html`、`dist-api/index.html`、`dist-deploy/index.html`（后二者 gitignore）。

---

## 2. 目录与职责

```text
src/
├─ main.ts             # 入口；API 模式先 restoreApi()
├─ App.vue             # 顶栏/导航/弹窗/主题/登录门禁
├─ ApiLogin.vue        # 账号密码登录（预置账号，无注册）
├─ store.ts            # 单例响应式 store + 业务动作
├─ model.ts            # Entry/Hub/Review/Audience 等类型
├─ data.ts             # 演示用户/工具数据
├─ access.ts           # 演示权限/角色目录
├─ catalog.ts          # 业务领域
├─ dashboard.ts        # 演示驾驶舱视图
├─ organization.ts     # 演示组织树
├─ api/
│  ├─ config.ts        # apiMode/apiBase/devPerson
│  ├─ client.ts        # fetch/session/错误/幂等/登录/下载
│  ├─ adapters.ts      # 后端 DTO → Entry/Review/Notice
│  └─ types.ts         # 后端响应 DTO 类型
├─ Market.vue          # 工具集市
├─ Detail.vue          # 工具详情/下载/收藏/评价
├─ Workspace.vue       # 我的空间/审核/排行（API 模式部分）
├─ Approvals.vue       # 审核中心（API 模式：待审/详情/通过/退回）
├─ OrgAdmin.vue        # 系统管理（API 模式：部门树/成员/新增子部门）
├─ Rankings.vue        # 排行榜（API 模式：工具/贡献者/部门）
├─ Dashboard.vue       # 驾驶舱（演示模式）
├─ ApiDashboard.vue    # API 模式驾驶舱（七类模板/视角切换/趋势/待办/部门对比）
├─ Administration.vue  # 系统管理（API 模式未接）
├─ Publish.vue         # 三步发布表单（Demo + API 模式）
├─ publishApi.ts       # 发布表单映射（类型/manifest/受众/版本恢复）
├─ ResourceCard.vue    # 工具卡
├─ CommandDeck.vue     # 快捷搜索
├─ AreaPicker.vue      # 业务领域选择
├─ AppIcon.vue         # 图标映射
└─ style/night/daylight.css
```

**原则**：

- 组件不直接 `fetch`；统一走 `src/api/client.ts`。
- 组件不直接拼后端 DTO；统一走 `src/api/adapters.ts`。
- 业务状态集中在 `store.ts`，但不要把所有新功能都堆进这个文件；超过合理规模时按域拆 composable。
- API 模式与 Demo 模式必须保持可切换；不要为了 API 模式破坏演示版。

---

## 3. 数据流与状态

```text
main.ts
  └─ apiMode ? restoreApi() : 直接挂载 App
      └─ ApiLogin
          └─ loginApi(username, password)
              └─ POST /auth/login
                  └─ loadApi()
                      ├─ GET /me
                      ├─ GET /me/views
                      ├─ GET /tools
                      ├─ GET /me/tools|favorites|reviews|notifications
                      └─ adapters → hub.entries / hub.notices
                          └─ computed library/mine/bookmarks/notices
                              └─ Market / Detail / Workspace
```

### 3.1 Store 结构

```ts
// store.ts（简化）
export const hub = reactive({ uid, entries, notices, drafts?, ... })
export const apiMode = ...
export const apiAuthenticated = ref(false)
export const library = computed(() => apiMode
  ? hub.entries.filter(e => e.status === '已上架')
  : hub.entries.filter(e => isVisible(e, me.value)))
export const mine = computed(() => hub.entries.filter(e => e.author === hub.uid))
export const bookmarks = computed(() => library.value.filter(e => e.savers.includes(hub.uid)))
```

- `Entry` 是前端统一工具模型；API DTO 不直接进入组件。
- `hub.entries` 在 API 模式包含“我的发布/收藏/评价”的条目；`library` 只保留已上架。
- `apiAuthenticated` 控制是否显示登录页；退出时清空 entries/notices 和详情缓存。
- Demo 模式用 `localStorage` 持久化；API 模式不写 localStorage（`persist` 直接返回）。
- `detailCache` 缓存详情 hydration Promise，避免重复请求。

### 3.2 页面导航

当前项目没有 Vue Router；`page` 是 store 中的联合类型（驾驶舱/工具集市/排行榜/我的空间/审核中心/系统管理），`App.vue` 条件渲染。

API 模式页面：

- `驾驶舱` → `ApiDashboard.vue`（`/dashboards/{template_key}` + `X-Assignment-Id`）
- `工具集市` → `Market.vue`
- `排行榜` → `Rankings.vue`
- `我的空间` → `Workspace.vue`（发布表单 `Publish.vue` + 草稿箱/退回重提）
- `审核中心` → `Approvals.vue`（当前账号有 `release.review` 任职时可见）
- `系统管理` → `OrgAdmin.vue`（当前账号有 `directory.read` 任职时可见；部门树/成员/新增子部门）
- 登录页 → `ApiLogin.vue`（账号 + 密码，无注册入口）

API 模式**未接**页面：

- 原 P0 前端页面已全部接入 API 模式；后续仅剩公司 SSO、生产化基础设施与体验优化。

### 3.3 真实页面 Playwright E2E

```powershell
cd backend
python -m e2e.frontend_e2e
```

脚本 `backend/e2e/rectification_e2e.py` 自动在 `127.0.0.1:8000` 启动一次性 FastAPI 后端（全新 SQLite 夹具）并在 `127.0.0.1:5173` 启动 `npm run dev:api`，然后用 Playwright（Chrome channel，回退 Chromium）在 1440×1000 桌面视口真实点击 Vue 页面并校验文字、状态变化、真实文件下载与失败态重试。`python -m e2e.frontend_e2e` 作为兼容入口委托执行同一套验收。当前基准报告写入 `backend/e2e/rectification/report.json` 与截图目录 `backend/e2e/rectification/`；早期 `backend/e2e/frontend-real/` 的 12 用例记录为历史证据，登录落点与页面文案已变更，不再作为验收依据。

---

## 4. API 契约与客户端

### 4.1 `api/client.ts`

- `request<T>(path, options)`：
  - 自动 `credentials: 'include'`；
  - 写请求自动生成 `Idempotency-Key`；
  - 401 时重新探测会话；
  - 解析 `{code,message,request_id,fields}` 为 `ApiError`。
- `loginUsername(username, password)`：预置账号密码登录；`POST /auth/login`，无注册入口。
- `loginDev(person, accessCode)`：仅本地 dev 模式兼容保留；不在登录页使用。
- `listApprovals` / `getApproval` / `decideApproval`：审核中心接口，请求携带 `X-Assignment-Id` 与 `If-Match`。
- `logoutSession()`：删除后端会话 + 本地状态。
- `downloadTool(toolId, versionId)`：创建下载 grant，再 fetch content。
- `apiUrl()` 处理根路径与子路径：
  - `VITE_API_BASE_URL=/api/v1`；
  - 子路径 `/easyhub/api/v1` 时，后端返回的 `/api/v1/downloads/...` 会重写为 `/easyhub/api/v1/downloads/...`。

### 4.2 后端 DTO 类型

`src/api/types.ts` 是手写 DTO；来源是 `backend/openapi.json` 与 `前端接口文档.md`。

新增字段时：

1. 后端 serializer 加字段；
2. `types.ts` 补类型；
3. `adapters.ts` 决定是否映射到 `Entry`；
4. 组件使用 `Entry` 字段；
5. 更新 `backend/openapi.json`、前端测试。

### 4.3 错误处理

```ts
try {
  await setFavorite(toolId, true)
} catch (error) {
  if (error instanceof ApiError) {
    toast(error.message)          // code 可用于分支
  }
}
```

- 不要只显示 HTTP 状态；使用后端 `message`。
- 表单字段错误用 `error.fields`。
- 401 由登录页/客户端统一处理；不要在每个组件里重复跳转。

### 4.4 关键请求头

| Header | 用途 |
|---|---|
| Cookie `easyhub_session` | 会话（HttpOnly） |
| `Idempotency-Key` | 写请求幂等；客户端自动生成 |
| `If-Match` | 评价修改/删除、审批、版本编辑等 |
| `X-Assignment-Id` | 管理/驾驶舱视角；写请求同时绑定幂等记录 |
| `X-App-Key` | 开放平台应用（前端一般不使用） |
| `X-Delegation-Token` | 本人在应用页或接入流程签发的一次性委托令牌（只存哈希，绑定单一 grant） |

---

## 5. 新增能力配方

### 5.1 新增一个 API 方法

1. 在 `types.ts` 加请求/响应类型。
2. 在 `client.ts` 加封装，不直接在组件 fetch：
   ```ts
   export const getSomething = () => request<Something>('/something')
   ```
3. 写操作如果需要 `If-Match`，显式传入 etag；幂等 key 默认自动。
4. 在 `store.ts` 加动作/状态；不要所有逻辑放组件。
5. 组件只调用 store/action，并处理 loading/empty/error。

### 5.2 新增页面

1. 决定 API 模式是否上线；未接时在 `navigate()` 阻止并提示。
2. 新建 `Xxx.vue`，用 `Entry`/DTO 类型，不直接依赖后端 snake_case 字段。
3. 在 `App.vue` 加页面条件；必要时加导航项。
4. 如果是 API 模式：
   - 数据加载放 `loadApi` 或页面 `onMounted`；
   - loading/empty/error 三态；
   - 退出登录清理状态。
5. 补 `tests/*.test.mjs` 或 Playwright 页面用例。
6. 更新本文件、`ARCHITECTURE.md`、README。

### 5.3 新增字段/适配

- 后端新增 `stats.xxx` → `Entry.base` 或 `Entry.api`。
- 后端新增人员/部门 → 更新 `teamIndex`/`domainFromApi` 映射；未知人员不要崩溃。
- 后端新增受众 → 更新 `audienceFromApi` 和可见性判断。
- **不要**把后端原始 DTO 传到 `Detail`/`Market`；先适配。

### 5.4 新增加载状态

```ts
const loading = ref(false)
const error = ref('')
async function load() {
  loading.value = true; error.value = ''
  try { /* */ } catch (e) { error.value = ... } finally { loading.value = false }
}
```

- 所有 API 页面要有 skeleton/empty/error 至少一个可读状态。
- 不要把 Promise rejection 留成 console error。

### 5.5 新增登录 / SSO

当前 `ApiLogin.vue` 是演示账号 + 访问码；生产替换为 SSO：

1. 把“访问码/账号”表单换成“公司 SSO 登录”按钮。
2. 跳转 `GET /api/v1/auth/sso/login?return_to=...`（后端实现）。
3. 回调后后端设置 `easyhub_session`；前端 `restoreApi()` 进入。
4. 退出调用 `/auth/logout`，如有 SLO 再跳 IdP。
5. 生产 build 设置 `VITE_ALLOW_DEV_LOGIN=false`。
6. 验收：未登录跳转、回跳、离职拒绝、退出失效。

---

## 6. 登录与门禁

- `main.ts` API 模式先 `restoreApi()`：
  - 当前实现用 `/me` 判断已有会话；后端也提供 `/auth/session` 供匿名探测，后续可切换；
  - 有会话加载数据；无会话显示 `ApiLogin`。
- `App.vue`：
  ```vue
  <ApiLogin v-if="apiMode && !apiAuthenticated" />
  <div v-else class="app">...</div>
  ```
- `ApiLogin` 调 `loginApi`，成功后 `apiAuthenticated=true`。
- 退出 `logoutApi()` 清空 entries/notices/detailCache，回到登录页。
- Cookie 是 HttpOnly；前端不要读/写 token。

**演示访问码只用于测试**，不能作为生产认证；`VITE_ALLOW_DEV_LOGIN=false` 时显示 SSO 提示。

---

## 7. UI / 设计系统

- 主题：`daylight.css` + `night.css`；`App.vue` 用 `dark` 切换 `night` class，记忆在 localStorage。
- 图标：`lucide-vue-next` + `AppIcon` 本地资产。
- 字体/图片：`src/assets`；Vite 单文件构建会内联。
- 组件风格：CSS scoped；全局变量在 `style.css`。
- 可访问性：
  - 按钮有 `aria-label`/`title`；
  - 搜索框、弹窗、通知有语义；
  - 遵循 `prefers-reduced-motion`（已有动效代码）。
- 响应式：已适配 320–1920；新增页面至少检查 390/768/1440。

---

## 8. 测试与验收

### 8.1 已有

- `npm test`：21 个 Node 规则测试（access/catalog/dashboard/model/submission 等）。
- `npm run check`：Vue/TS 类型检查。
- 后端 Playwright：32/32，点击 Swagger API；**不是产品 UI E2E**。
- 前端 API 模式：已用 Playwright 验证登录/集市/详情/我的空间/通知/退出。

### 8.2 新增前端功能的 DoD

- [ ] `npm run check` 通过；
- [ ] 相关 Node 测试通过；
- [ ] API 模式真实浏览器走通；
- [ ] Demo 模式不被破坏；
- [ ] loading/empty/error；
- [ ] 移动端 390px 不横向溢出；
- [ ] 无 console/page error（允许匿名会话探测 401）；
- [ ] 退出登录清状态；
- [ ] 构建产物可部署（根/子路径）。

### 8.3 未来需要补

- 产品页面 Playwright（当前只测 Swagger）；
- 登录/SSO 回调 E2E；
- 视觉回归/可访问性扫描；
- 大列表虚拟滚动/分页（当前 `/tools?limit=100`）。

---

## 9. 构建与部署

### 9.1 根路径（生产推荐）

```powershell
# .env.api
VITE_API_MODE=true
VITE_API_BASE_URL=/api/v1
VITE_ALLOW_DEV_LOGIN=false
npm run build:api
# 部署 dist-api/index.html 到 Nginx root
```

### 9.2 子路径（测试环境）

```powershell
# .env.deploy
VITE_API_MODE=true
VITE_API_BASE_URL=/easyhub/api/v1
VITE_ALLOW_DEV_LOGIN=true   # 仅测试
npm run build:deploy
# 部署 dist-deploy/index.html 到 /opt/easyhub/frontend/
```

Nginx 需要：
- `/easyhub/` 静态；
- `/easyhub/api/` 反代 `127.0.0.1:8000/api/`；
- 前端 `apiUrl()` 会把 `/api/v1/downloads` 重写为子路径。

### 9.3 生产 SSO 构建

- `VITE_ALLOW_DEV_LOGIN=false`；
- `VITE_API_BASE_URL=/api/v1`（或子路径）；
- 登录页替换 SSO；
- `VITE_DEV_PERSON` 不参与生产；
- 不要提交真实访问码/密钥。

---

## 10. 性能与演进

### 当前

- 单文件 HTML ~6.9 MB（含图片/字体/样式），首屏依赖内联资源；
- API 模式 `listTools({limit:100})` 一次加载，集市仍在前端过滤/排序；
- 详情 hydrate 按需请求；收藏/评价乐观更新；
- 评论/通知数量小，未做虚拟滚动。

### 演进建议

1. **API 分页/筛选交给后端**：`/tools` 用 cursor，前端不再全量加载。
2. **路由化**：引入 Vue Router，支持直达/刷新/多页面代码分割。
3. **状态按域拆分**：`catalogStore`/`authStore`/`notificationsStore`，减少单 store 体积。
4. **Dashboard/Rankings/Admin/Publish 接 API**：优先只读驾驶舱与排行，再写操作。
5. **SSO**：替换 `ApiLogin`，加回调/退出。
6. **组件库/设计 tokens**：统一间距、颜色、空态、加载态。
7. **E2E 产品页面**：Playwright 覆盖真实前端流程，不再只点 Swagger。
8. **错误上报/埋点**：接公司监控；不要上报 token/访问码。

### 已知债务

- `store.ts` 较大，Demo 与 API 模式耦合在同一文件。
- `Entry.author` 是数字索引；API 人员通过 `p_lin → 0` 映射，未知人员回退 0。
- `Dashboard/Admin/Publish` 在 API 模式隐藏，不是“已实现”。
- `ApiLogin` 的访问码是共享测试闸门，不是用户级认证。
- 前端没有 router，页面状态刷新依赖 store 默认值。
- 集市全量加载 + 前端过滤，工具量大时需后端分页/搜索。

---

## 11. 组件开发约定

- 组件 props 明确类型；不接收 `any` DTO。
- 事件用 `defineEmits`；不要直接改父组件对象（当前 store 是共享可变的例外）。
- 弹窗由 `App.vue` 的 `modal` 状态管理；新弹窗要加关闭/Escape 行为。
- 所有异步按钮有 loading/disabled；失败 toast。
- 不要吞掉错误；至少 `toast` + console 可诊断。
- 新增图标优先 `lucide-vue-next` 或 `assets/icons`。
- 新增文案保持中文；专业术语与后端一致（如“受众”“任职”“上架”）。

---

## 12. Definition of Done

- [ ] 类型检查/规则测试通过；
- [ ] Demo 与 API 模式均可运行；
- [ ] API 模式真实登录/数据/错误路径验证；
- [ ] 新字段经过 adapter，不泄漏后端字段；
- [ ] 退出登录/刷新/401 行为正确；
- [ ] 移动端与主题检查；
- [ ] 构建产物在目标路径可加载；
- [ ] 更新本文件、`ARCHITECTURE.md`、README/接口文档；
- [ ] 生产构建关闭 `VITE_ALLOW_DEV_LOGIN`，不包含访问码/密钥。
