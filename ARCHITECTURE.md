# Easy Hub 架构设计文档

> 版本：v1.0（对应仓库当前实现）
> 范围：后端 FastAPI、MySQL/Redis、Vue 前端、测试与部署。
> 代码基线：`backend/` + `src/`。当前测试环境是**演示部署**，生产接入要求见 [`PRODUCTION_DEPLOYMENT.md`](./PRODUCTION_DEPLOYMENT.md)。
> 开发指南：[`BACKEND_DEVELOPMENT.md`](./BACKEND_DEVELOPMENT.md) · [`FRONTEND_DEVELOPMENT.md`](./FRONTEND_DEVELOPMENT.md)。

---

## 1. 系统概览

Easy Hub 是部门内部的效率工具集市与治理平台。核心能力：

- 组织/部门/任职/角色权限；
- 工具发布、审批、上架、归档、移交；
- 受众可见性（本团队、下级、指定团队、全组织）；
- 下载分发与短期下载凭据；
- 收藏、评价、通知；
- 使用事实回传、积分账本、排行与驾驶舱；
- 审计；
- 开放平台应用授权、应用请求日志、应用侧工具/下载；
- 只读 MCP 入口。

### 1.1 关键设计目标

| 目标 | 设计手段 |
|---|---|
| 权限边界可信 | 所有读取/下载按“当前任职 + 部门范围 + 工具受众”判定 |
| 操作可追溯 | 审计、账本、应用请求日志、下载记录 |
| 并发安全 | ETag/If-Match、行锁、唯一约束、幂等占位、积分因果唯一 |
| 可扩展 | `org_id` 全表隔离、受众策略、角色策略、MySQL/Redis 外置 |
| 可解释指标 | 指标定义、分子/分母、样本量、数据质量状态 |
| 渐进式前端 | Demo 模式与 API 模式并存，API 客户端/适配器分层 |

### 1.2 非目标（当前未实现）

- 真实公司 SSO（当前只有演示登录）；
- 对象存储/病毒扫描（当前本地磁盘）；
- Outbox/消息队列（通知和统计同步写）；
- 多租户路由/独立组织实例（数据层已 `org_id` 隔离，但未做租户路由）；
- 全局限流（当前每 worker 内存限流）。

### 1.3 关键架构决策

1. **单体分层优先**：FastAPI 单应用 + 模块化路由/服务，不引入微服务，降低试点运维成本。
2. **数据库以 MySQL 为生产目标**：SQLite 只做本地开发；SQLAlchemy 方言适配 MySQL/SQLite（并保留 PostgreSQL 兼容分支）。
3. **Redis 只做缓存，不做事实源**：缓存可降级为进程内，事实仍在 MySQL。
4. **账本不可变**：积分用追加式 `score_entries`，冲销是负向记录；`score_causes` 保证因果唯一。
5. **前端双模式**：演示模式继续服务 UI 评审；API 模式按真实后端接线，避免一次性重写。
6. **部署不依赖容器**：systemd + Nginx + 原生 MySQL/Redis。

---

## 2. 系统上下文与部署拓扑

```mermaid
flowchart LR
    U[员工浏览器] -->|HTTPS| N[Nginx / 公司 SSO 网关]
    N -->|127.0.0.1:8000| A[FastAPI uvicorn workers]
    A -->|SQL| M[(MySQL 8)]
    A -->|缓存/失效| R[(Redis 7)]
    A -->|文件| S[(附件存储)]
    A -->|只读工具| MCP[MCP 客户端]
    EXT[开放平台应用] -->|X-App-Key| N
    N --> A
```

### 2.1 进程内结构

```text
uvicorn worker
  └─ FastAPI app
      ├─ 中间件链：CORS → RequestContext → AppRequestLog → BodyLimit → RateLimit → Idempotency
      ├─ 路由层 routers/*
      ├─ 服务层 services/*
      ├─ 序列化层 serializers.py
      ├─ 模型层 models.py
      └─ SQLAlchemy Session（每请求一个）
```

### 2.2 当前测试环境

- Debian 12，Nginx 80 子路径 `/easyhub/`；
- FastAPI systemd，127.0.0.1:8000，1 worker；
- 本机 MySQL 8 + Redis 7；
- 页面登录（预置账号 + 密码，PBKDF2 哈希存储；不开放注册），不是生产认证；
- 前端 `dist-deploy` 单文件。

生产目标：HTTPS + 公司 SSO + 4-8 workers + MySQL/Redis 内网，详见生产部署文档。

---

## 3. 后端架构

### 3.1 分层职责

| 层 | 目录 | 职责 |
|---|---|---|
| 应用装配 | `app/main.py` | `create_app`、lifespan、中间件、异常处理、路由注册、`/health`、`/ready` |
| 配置 | `app/config.py` | `EASYHUB_*`、生产守卫、连接池/缓存/限流参数 |
| 数据访问 | `app/database.py` | engine、连接池、SQLite WAL、session factory |
| 模型 | `app/models.py` | SQLAlchemy 2.0 声明式模型、索引、唯一约束 |
| 路由 | `app/routers/*.py` | HTTP 契约、参数校验、状态码、ETag/幂等头 |
| 服务 | `app/services/*.py` | 权限、组织树、积分、缓存、预览、通知、统计 SQL |
| 序列化 | `app/serializers.py` | 领域对象 → 前端线格式（DTO） |
| 请求 Schema | `app/schemas.py` | Pydantic 入参，`extra=forbid` |
| 依赖 | `app/deps.py` | 当前用户、DB、配置；开发登录旁路 |
| 错误 | `app/errors.py` | 统一 `{code,message,request_id,fields}` |
| 中间件 | `app/middleware.py`、`limits.py` | 请求 ID、应用日志、幂等、限流、Body 限额 |

### 3.2 应用工厂与生命周期

`create_app(settings, seed=...)`：

1. `Settings.validate()`：生产环境拒绝 SQLite/dev 模式/insecure cookie/自动建表/自动播种/wildcard CORS。
2. 构建 engine 与 session factory。
3. lifespan：
   - 可选 `init_db`（仅 `auto_create=true`，生产必须 false）；
   - 创建 storage 目录；
   - 调整 anyio 线程池（`threadpool_tokens`）；
   - 可选 `seed_all`（仅开发/测试）；
   - 关闭缓存、释放 engine。
4. 构建内存/Redis 缓存后端（`build_cache`）。
5. 注册中间件、异常处理、路由。

### 3.3 中间件顺序

`app.add_middleware` 后添加的在外层，实际请求顺序：

```text
CORS
 └─ RequestContextMiddleware        # request_id、X-Request-Id、请求日志
     └─ AppRequestLogMiddleware     # X-App-Key 请求写 AppRequestLog
         └─ BodyLimitMiddleware     # JSON/上传大小上限
             └─ RateLimitMiddleware # 登录/读/写固定窗口
                 └─ IdempotencyMiddleware
                     └─ Router
```

- `RequestContext`：生成/透传 request id，绑定日志。
- `AppRequestLog`：应用密钥请求的状态/耗时/成功。
- `BodyLimit`：413。
- `RateLimit`：内存固定窗口；多 worker 不共享。
- `Idempotency`：写请求必须有 `Idempotency-Key`（auth/usage 等跳过）。

### 3.4 依赖注入与会话

- `get_db`：每请求一个 SQLAlchemy Session，路由/service 共用。
- `get_current_person`：解析 `easyhub_session` Cookie；开发模式支持 `X-Dev-Person`；生产关闭。
- `get_settings`：应用配置。
- 路由内显式 `db.commit()` 形成请求级 Unit of Work；异常由 FastAPI 处理器转统一错误。

### 3.5 错误契约

```json
{
  "code": "FORBIDDEN",
  "message": "当前任职无权执行该操作。",
  "request_id": "req_...",
  "fields": [{"path": "field", "message": "..."}],
  "details": {}
}
```

HTTP 状态码映射：400/401/403/404/409/410/413/415/422/428/429/500/503。

### 3.6 OpenAPI / API 规模

- OpenAPI 3.1：`/api/v1/openapi.json`；
- 79 条路径 / 91 个操作；
- 路由前缀：`auth`、`me`、`tools`、`downloads`、`domains`、`applications`、`grants`、`departments`、`memberships`、`assignments`、`roles`、`audits`、`versions`、`artifacts`、`approvals`、`dashboards`、`rankings`、`statistics`、`usage-events`、`mcp`。

---

## 4. 数据结构

### 4.1 约定

- **主键**：字符串 ID，前缀区分实体（`t_`、`v_`、`p_`、`dep_`、`sc_` 等）。
- **租户**：几乎所有业务表带 `org_id`，查询显式限定组织；组织内唯一约束也带 `org_id`。
- **时间**：数据库存 UTC naive `DATETIME`；对外用组织时区 `Asia/Shanghai` 序列化；日聚合用本地日期换算。
- **JSON**：受众 ID、manifest、tags、权限 key、审计快照、请求响应快照、payload。
- **软状态**：状态字段 + 时间戳（`archived_at`、`revoked_at`、`read_at` 等），不物理删除业务事实。
- **版本**：`revision` 乐观并发；`If-Match`/ETag 对应 revision。

### 4.2 核心 ER 关系

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ DEPARTMENTS : owns
    ORGANIZATIONS ||--o{ PERSONS : employs
    ORGANIZATIONS ||--o{ ROLES : defines
    DEPARTMENTS ||--o{ MEMBERSHIPS : has
    PERSONS ||--o{ MEMBERSHIPS : belongs
    PERSONS ||--o{ ASSIGNMENTS : holds
    ROLES ||--o{ ASSIGNMENTS : grants
    PERSONS ||--o{ TOOLS : creates
    DEPARTMENTS ||--o{ TOOLS : owns
    TOOLS ||--o{ TOOL_VERSIONS : versions
    TOOL_VERSIONS ||--o| ARTIFACTS : file
    TOOLS ||--o{ OWNERSHIP_HISTORY : ownership
    TOOLS ||--o{ APPROVALS : review
    TOOLS ||--o{ TRANSFERS : transfer
    TOOLS ||--o{ FAVORITES : saved
    TOOLS ||--o{ REVIEWS : rated
    REVIEWS ||--o{ REVIEW_REVISIONS : history
    TOOLS ||--o{ DOWNLOADS : downloaded
    TOOLS ||--o{ USAGE_FACTS : used
    TOOLS ||--o{ SCORE_ENTRIES : scored
    TOOLS ||--o{ SCORE_CAUSES : cause
    APPLICATIONS ||--o{ APPLICATION_GRANTS : grants
    APPLICATIONS ||--o{ APP_REQUEST_LOGS : logs
```

> 为了可读性只画主要关系；实际外键/索引见 §4.3。

### 4.3 表结构（28 张业务表）

#### A. 组织、人员、角色、会话

| 表 | 关键字段 | 说明/约束 |
|---|---|---|
| `organizations` | `id`, `display_name`, `time_zone`, `created_at` | 组织根；时区用于展示/日聚合 |
| `departments` | `id`, `org_id`, `code`, `name`, `normalized_name`, `parent_id`, `path_ids`(JSON), `status`, `revision` | `(org_id, code)` 唯一；部门树用 `path_ids`/父指针；状态 ACTIVE |
| `persons` | `id`, `org_id`, `display_name`, `avatar_url`, `status`, `job_title` | 员工；状态 ACTIVE/DISABLED 等 |
| `memberships` | `id`, `org_id`, `person_id`, `department_id`, `is_primary`, `valid_from`, `valid_to`, `revision` | 主属/兼任有效期；应用层保证同一时刻一个主属 |
| `roles` | `id`, `org_id`, `code`, `display_name`, `normalized_name`, `status`, `permission_keys`(JSON), `template_keys`(JSON), `revision` | `(org_id, code)` 唯一；角色策略可克隆/改名/停用 |
| `assignments` | `id`, `org_id`, `person_id`, `role_id`, `scope_kind`, `scope_id`, `scope_label`, `include_descendants`, `valid_from`, `valid_to`, `revoked_at`, `revision` | 人员-角色-范围；`scope_kind` = SELF/DEPARTMENT/ROOT |
| `sessions` | `id`(token 的 SHA-256), `person_id`, `created_at`, `expires_at` | Cookie 只存随机 token，DB 存哈希；过期删除 |

**权限模型**：

- `roles.permission_keys` 是能力集合（如 `tools.read`、`release.review`、`departments.manage`）。
- `assignments.scope_kind/scope_id` 决定能力作用范围：
  - `SELF`：本人；
  - `DEPARTMENT`：某部门（是否含下级由 `include_descendants`）；
  - `ROOT`：全组织。
- 读取视角由 `TEMPLATE_CAPABILITY` + 角色 `template_keys` 决定。
- `scope_label` 是缓存字段，但 `access.scope_label` 会按当前部门名重算，避免陈旧。

#### B. 工具、版本、附件、归属、审批、移交

| 表 | 关键字段 | 说明/约束 |
|---|---|---|
| `tools` | `id`, `org_id`, `kind`, `name`, `summary`, `instructions`, `domain_id`, `tags`(JSON), `creator_id`, `origin_dept_id`, `owner_dept_id`, `maintainer_id`, `status`, `current_version_id`, `audience_mode`, `audience_department_ids`(JSON), `first_listed_at`, `archived_at`, `suspended_at`, `revision` | 工具聚合根；状态 DRAFT/LISTED/ARCHIVED/SUSPENDED；`kind` SKILL/MCP/UTILITY/SCRIPT |
| `tool_versions` | `id`, `tool_id`, `semver`, `change_note`, `source_type`, `artifact_id`, `https_url`, `manifest`(JSON), `state`, `draft_step`, `audience_mode`, `audience_department_ids`, `submitted_by_id/at`, `published_at`, `returned_reason`, `revision` | `(tool_id, semver)` 唯一；状态 DRAFT/PENDING/APPROVED/RETURNED；版本有自己的受众 |
| `artifacts` | `id`, `org_id`, `filename`, `size_bytes`, `sha256`, `object_ref`, `check_state`, `check_reason`, `uploaded_by_id` | 本地文件对象；`check_state` PENDING/PASSED/FAILED；下载前校验 SHA-256 |
| `ownership_history` | `id`, `tool_id`, `owner_dept_id`, `maintainer_id`, `valid_from`, `valid_to` | 归属/维护人时间线；移交和上架写入；积分归属用 `owner_at` 查询 |
| `approvals` | `id`, `org_id`, `subject_type`, `tool_id`, `version_id`, `transfer_id`, `submitted_by_id`, `scope_kind`, `scope_id`, `scope_label`, `state`, `decided_by_id`, `reason`, `decided_at`, `due_at`, `revision` | 审核任务；`subject_type` VERSION/TRANSFER；状态 OPEN/UNASSIGNED/APPROVED/RETURNED |
| `transfers` | `id`, `org_id`, `tool_id`, `from/to_dept`, `from/to_maintainer`, `audience_mode`, `audience_department_ids`, `reason`, `state`, `sender_confirmed_at`, `receiver_confirmed_at`, `effective_at`, `revision` | 移交；状态 PENDING_CONFIRM/PENDING_APPROVAL/EFFECTIVE |

**工具生命周期**（工具状态与版本状态是两套状态）：

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> LISTED: 版本审批通过
    DRAFT --> DRAFT: 提交待审 / 退回 / 重提（版本状态变化）
    LISTED --> ARCHIVED: 作者归档/下架
    LISTED --> SUSPENDED: 管理员紧急下架
```

- 工具状态：`DRAFT`、`LISTED`、`ARCHIVED`、`SUSPENDED`。
- 版本状态：`DRAFT`、`PENDING`、`APPROVED`、`RETURNED`。
- 提交审批时，工具仍保持 `DRAFT`，版本变为 `PENDING`；审批通过才把工具置为 `LISTED`。
- 当前没有独立的“恢复上架”接口；如需要，应在生产前明确状态迁移并补测试。

#### C. 互动：收藏、评价

| 表 | 关键字段 | 说明/约束 |
|---|---|---|
| `favorites` | `id`, `org_id`, `tool_id`, `person_id`, `active`, `saved_at`, `revision` | `(tool_id, person_id)` 唯一；取消收藏用 `active=false`，不是删除 |
| `reviews` | `id`, `org_id`, `tool_id`, `person_id`, `version_id`, `score`, `text`, `state`, `revision` | `(tool_id, person_id)` 唯一；ACTIVE/RETRACTED；评分 1-5 |
| `review_revisions` | `id`, `review_id`, `score`, `text`, `state`, `version_id`, `actor_id`, `created_at` | 评价历史快照；用于审计/冲销判断 |

#### D. 使用、积分、下载

| 表 | 关键字段 | 说明/约束 |
|---|---|---|
| `usage_facts` | `id`, `org_id`, `event_id`, `execution_id`, `type`, `tool_id`, `version_id`, `person_id`, `app_id`, `channel`, `occurred_at`, `received_at`, `provider_dept_id`, `consumer_dept_id`, `status`, `source_ref`, `payload` | 事实表；`(org_id, app_id, event_id)` 与 `(org_id, tool_id, execution_id, type)` 唯一；状态 accepted/pending_review |
| `score_entries` | `id`, `org_id`, `person_id`, `tool_id`, `department_id`, `reason`, `delta`, `rule_version`, `cause_id`, `reversal_of`, `occurred_at` | 追加式账本；冲销为负 delta + `reversal_of` |
| `score_causes` | `id`, `org_id`, `tool_id`, `reason`, `cause_id`, `state`, `created_at`, `updated_at` | `(org, tool, reason, cause)` 唯一；OPEN/REVERSED；并发抢占/重开 |
| `downloads` | `id`, `org_id`, `tool_id`, `version_id`, `artifact_id`, `person_id`, `app_id`, `assignment_id`, `status`, `created_at`, `expires_at`, `completed_at` | 短期下载凭据；PENDING/COMPLETED/EXPIRED/REVOKED；绑定申请时的 assignment |

**积分规则 v1**：

| reason | delta | 去重 |
|---|---:|---|
| FIRST_LISTED | +20 | 每工具一次 |
| FIRST_USE | +1 | 每工具、每个非作者/非维护人一次 |
| FAVORITE | +2 | 从无到有收藏，每人每工具一次 |
| POSITIVE_REVIEW | +3 | 评价从非好评变为 4/5 星 |

浏览、下载、分享点击、版本发布、无人值守调用不加分。取消收藏/降星/撤评产生负向冲销。

#### E. 开放平台、治理、系统表

| 表 | 关键字段 | 说明/约束 |
|---|---|---|
| `applications` | `id`, `org_id`, `owner_id`, `department_id`, `name`, `purpose`, `status`, `api_key_hash`, `scopes`(JSON), `valid_to` | `(org_id, name)` 唯一；key 只存 SHA-256；ACTIVE/PAUSED/REVOKED |
| `application_grants` | `id`, `org_id`, `app_id`, `scopes`, `audience_mode`, `audience_department_ids`, `valid_to`, `status`, `revision`, `revoked_at` | 应用授权；ACTIVE/REVOKED；audience 决定应用可访问工具范围 |
| `app_request_logs` | `id`, `org_id`, `app_id`, `method`, `path`, `status_code`, `success`, `duration_ms`, `person_id`, `created_at` | 应用密钥请求日志；应用工作台 P95/成功率来源 |
| `audits` | `id`, `org_id`, `actor_id`, `actor_snapshot`, `assignment_id`, `scope_kind`, `scope_id`, `action`, `object_type`, `object_id`, `object_snapshot`, `before`, `after`, `reason`, `request_id`, `occurred_at` | 审计；按 scope 过滤；before/after JSON |
| `notifications` | `id`, `org_id`, `person_id`, `type`, `text`, `target_type`, `target_id`, `created_at`, `read_at` | 站内通知；同步写入 |
| `previews` | `id`, `org_id`, `kind`, `actor_id`, `object_type`, `object_id`, `revision`, `payload`, `expires_at`, `consumed_at` | 预览/危险操作一次性凭据 |
| `idempotency_records` | `key`, `person_id`, `method`, `path`, `body_hash`, `state`, `status_code`, `content_type`, `response_body`, `response_headers`, `created_at` | **复合主键** `(key, person_id)`；PENDING/DONE；响应重放 |
| `domains` | `id`, `org_id`, `display_name`, `normalized_name`, `icon_key`, `sort_order`, `status`, `revision` | 业务领域；排序/迁移 |

### 4.4 受众模型

`audience_mode`：

| 模式 | 可见部门 | 典型场景 |
|---|---|---|
| `OWNER_ONLY` | 仅 `owner_dept_id` | 本团队内部 |
| `OWNER_TREE` | 所有者部门 + 所有下级 | 团队及下级 |
| `SELECTED` | 所有者 + 明确选择的 ACTIVE 部门 | 跨团队定向 |
| `ORG` | 组织根下全部 ACTIVE 部门 | 全组织 |

`tools` 有自己的受众，`tool_versions` 也有版本级受众；两者都需通过才可见。`access.audience_departments` 计算目标集合，`department_visible_under` 按部门树自上而下判断可见性：查看部门的子树与受众部门集合有交集即可见（根部门可见整棵部门树，上级部门覆盖下级，同级不越权）。

所有员工默认有个人驾驶舱；`views_for` 会为创建或维护过任意工具的 SELF 任职动态附加 `creator`（个人运营）视角，无需额外角色分配。

### 4.5 关键不变量

1. 所有业务查询带 `org_id`；跨组织不可见。
2. `persons` 同一时刻只有一个主属（应用层保证）。
3. `(tool_id, person_id)` 收藏/评价唯一。
4. `(tool_id, semver)` 版本唯一。
5. `(org_id, code)` 部门/角色唯一；`(org_id, name)` 应用唯一。
6. `score_causes` 因果唯一；同一 cause 不能并发重复入账。
7. `usage_facts` 两个唯一键防重复回传。
8. `sessions.id` 是 token 哈希；`applications.api_key_hash` 是 key 哈希。
9. `downloads` 绑定 `assignment_id`；内容端重验任职/受众/版本/摘要。
10. `approvals` 终态不可重复决策；`transfers` 终态不可重复确认。

### 4.6 索引策略

| 场景 | 索引 |
|---|---|
| 组织/部门树 | `ix_department_parent(org_id,parent_id)`, `ix_department_status` |
| 工具列表/归属 | `ix_tool_owner_status(org_id,owner_dept_id,status)`, `ix_tool_status` |
| 版本 | `ix_version_tool(tool_id,state)` |
| 事实统计 | `ix_fact_occurred`, `ix_fact_type_time`, `ix_fact_provider_time`, `ix_fact_consumer_time` |
| 积分 | `ix_score_person/department/tool/reason_time` |
| 审计 | `ix_audit_scope(org_id,scope_kind,scope_id,occurred_at)`, `ix_audit_object` |
| 下载 | `ix_download_person/status/app` |
| 评价/收藏 | `ix_review_tool_state`, `ix_favorite_person_active` |
| 应用 | `ix_grant_app`, `ix_app_log(org_id,app_id,created_at)` |

> 索引随 Alembic 初始迁移创建；MySQL 上按实际慢查询再补。

---

## 5. 关键流程

### 5.1 登录与会话

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant D as MySQL
    B->>A: POST /auth/login {username, password}
    A->>A: 查预置账号 + 校验 PBKDF2 密码哈希
    A->>D: 查 Person
    A->>D: INSERT sessions(id=sha256(token), expires_at)
    A-->>B: Set-Cookie easyhub_session=token
    B->>A: GET /me (Cookie)
    A->>D: SELECT sessions by token hash
    A->>D: 查 primary membership/assignments
    A-->>B: person + department + actions
```

预置账号由组织/HR 导入（pilot 用 `seed.py`），无自助注册接口；`person.username` + `person.password_hash`（PBKDF2-HMAC-SHA256）。`/auth/dev-login` 与 `X-Dev-Person` 仅在 `EASYHUB_DEV_MODE=true` 时开放，供测试与脚本使用。生产应由公司 SSO 完成身份校验，再复用 `create_session`（见生产文档 §9）。

### 5.2 集市可见性

1. `get_current_person` 得到当前用户。
2. `access.primary_department` 取当前主属。
3. `catalog.visible_listed` 过滤 `status=LISTED` 且受众覆盖当前部门。
4. 统计/排序/分页（当前分页为过滤后内存 + offset 游标）。
5. `tool_cards` 批量取作者/领域/部门/版本/统计，避免逐工具 N+1。

### 5.3 发布与审批

```mermaid
sequenceDiagram
    participant C as Creator
    participant A as API
    participant D as MySQL
    participant R as Reviewer
    C->>A: POST /tools + /versions
    A->>D: tools(DRAFT) + tool_versions(DRAFT)
    C->>A: POST /artifacts (文件)
    A->>D: artifacts(PENDING/PASSED) + SHA256
    C->>A: POST /versions/{id}/submit-preview
    A->>D: previews 一次性凭据
    C->>A: POST /versions/{id}/submit
    A->>D: 创建 Approval(OPEN/UNASSIGNED)
    A->>D: 选审核人（排除作者/维护人）
    R->>A: POST /approvals/{id}/decision (If-Match)
    A->>D: lock approval + version/tool
    A->>D: version APPROVED, tool LISTED, first_listed_at
    A->>D: FIRST_LISTED + audit + notification
```

审批范围由受众 LCA（最近公共祖先）计算：全组织则 ROOT，否则 DEPARTMENT。作者不能自审，审核人必须是该范围有 `release.review` 的任职。

### 5.4 下载

```mermaid
sequenceDiagram
    participant U as User/App
    participant A as API
    participant D as MySQL
    participant F as Storage
    U->>A: POST /tools/{id}/downloads
    A->>D: 校验可见性/版本/附件/任职
    A->>D: INSERT downloads(PENDING, assignment_id, expires_at)
    U->>A: GET /downloads/{id}/content
    A->>D: 校验状态/期限/assignment/受众
    A->>F: 读取文件并 SHA-256 校验
    A->>D: COMPLETED + DOWNLOAD_COMPLETED fact
    A-->>U: FileResponse (no-store)
```

应用下载使用 `X-App-Key`；委托用户使用本人领取、仅存哈希且绑定单一 grant 的 `X-Delegation-Token`，兑换内容时重新校验令牌、人员、应用、grant、受众与 `downloads.delegation_id`；应用授权 scope 必须包含 `tools.download`。只有开发/测试模式保留 `X-Delegated-Person` 兼容。

### 5.5 使用事实 → 积分

```mermaid
sequenceDiagram
    participant App as External App
    participant A as API
    participant D as MySQL
    App->>A: POST /usage-events (X-App-Key + X-Delegation-Token)
    A->>D: validate application, grant, token and required scope
    A->>D: INSERT usage_facts (event/execution 唯一)
    alt 首次有效使用
        A->>D: INSERT score_causes ON CONFLICT DO NOTHING
        A->>D: INSERT score_entries(+1)
    end
    A-->>App: 201/200 duplicate
```

- 事实去重：`(org, app, event_id)` 与跨来源 `(org, tool, execution_id)`；不同类型的历史重复由迁移生成冲突清单并进入核查，不静默合并或删除。
- 积分去重：`score_causes` 唯一，赢家写账本，输家不写。
- 撤收藏/降星/撤评：关闭 cause + 负向 `score_entries`；重新收藏/好评可重开 cause。

### 5.6 驾驶舱/统计

- `routers/dashboards.py`：模板 → `personal/creator/department/organization/...`；
- `services/metrics_sql.py`：SQL 聚合（次数、去重人数、工具数、跨部门、趋势、员工数）；
- `services/cache.py`：L1（进程）+ L2（Redis），`cached` 包装；写操作 `invalidate_cache` 递增 epoch；
- 指标返回 `value/numerator/denominator/sample_size/data_status/reason`，低样本隐藏。

### 5.7 开放平台

- `POST /applications` 只登记 `PENDING` 应用；`POST /applications/{id}/grant-requests` 申请 scope/audience/委托方式/期限/用途，独立审批人通过 `POST /applications/{id}/grants` 批准或 `POST /grant-requests/{id}/return` 退回；
- 获批后 `POST /applications/{id}/rotate-key` 由负责人凭 `If-Match` 一次性领取 `api_key`；幂等重放不再返回凭据；
- 应用请求使用 `X-App-Key`，`AppRequestLogMiddleware` 只把经核验的委托令牌主体写入请求日志；
- `GET /applications/{id}/tools` 按应用受众与委托资格的交集过滤；
- `POST /applications/{id}/delegation-tokens` 由本人领取一次性返回的 `X-Delegation-Token`（数据库只存哈希，绑定单一 grant）；`POST .../downloads` 与 `/usage-events` 使用该令牌并在每次调用、每次兑换时重验；
- 工作台应用指标读 `AppRequestLog`。

---

## 6. 设计模式

### 6.1 后端

| 模式 | 落点 | 作用 | 代价/注意 |
|---|---|---|---|
| 应用工厂 | `main.create_app` | 测试/部署可注入配置 | 全局 `app` 仍为默认实例 |
| 分层架构 | routers/services/models | 契约/业务/数据分离 | 服务层不是纯 repository，部分路由直接查 DB |
| 依赖注入 | FastAPI `Depends` | DB/用户/配置可替换 | 同步 Session，非 async ORM |
| 中间件管道 | middleware/limits | 横切：ID、幂等、限流、体限、应用日志 | 每 worker 独立限流 |
| DTO/序列化 | `serializers.py` | 领域对象与前端契约解耦 | 部分字段手工拼装 |
| 策略模式 | `audience_departments`, `metrics_sql.local_date_expr`, `score._claim_cause` | 受众/方言差异 | MySQL/SQLite/PG 分支需测试 |
| 策略/政策 | `access.require_permission`, `can_review` | 权限集中判定 | 仍需路由显式调用 |
| Unit of Work | 每请求 Session + route commit | 事务边界清晰 | 跨 service 的提交需谨慎 |
| 乐观并发 | `revision` + `If-Match`/ETag | 防丢失更新 | 仅覆盖显式使用的前置条件 |
| 行锁 | `services/locking.py` | 同对象并发串行化 | SQLite 忽略；MySQL/PG 有效 |
| 幂等键 | `IdempotencyMiddleware` | 写请求重放安全 | 需客户端生成新 key |
| Cache-Aside | `services/cache.py` | 驾驶舱/集市/详情降载 | 15s 陈旧；Redis 故障降级 |
| 账本/事件溯源-lite | `score_entries` + `score_causes` | 可审计、可冲销 | 查询需聚合，不能改历史 |
| 状态机 | tool/version/approval/transfer/download | 明确合法迁移 | 状态常量分散在路由，未集中 enum |
| 游标分页 | `services/pagination.py` | 过滤上下文绑定，防跨筛选游标 | offset 不是 keyset，深页仍慢 |
| 适配器 | `mcp.py`, `applications.py` | 外部协议/应用访问适配 | MCP 仍是只读子集 |
| 配置守卫 | `Settings.validate` | 生产误配即失败 | 需要部署前自检 |
| 种子夹具 | `seed.py` | 测试/演示可重复 | 绝不能用于生产 |

### 6.2 前端

| 模式 | 落点 | 作用 |
|---|---|---|
| 单例响应式 Store | `src/store.ts` | 无 Pinia/Vuex，`reactive` + `computed` 共享状态 |
| 双模式 | `apiMode` / `isDemo` | 演示 UI 与真实 API 并存 |
| API Client 封装 | `src/api/client.ts` | fetch、Cookie、幂等键、错误映射、401 重试 |
| 适配器 | `src/api/adapters.ts` | 后端 DTO → 前端 `Entry`/`Review`/`Notice` |
| 组件组合 | `App.vue` + 页面/弹窗组件 | 页面切换、模态、主题 |
| 乐观 UI | 收藏/评价 | 先更新本地，再以服务端结果校正 |
| 单文件构建 | `vite-plugin-singlefile` | 一个 HTML 部署，降低静态资源运维 |
| 登录页 | `ApiLogin.vue` | 预置账号 + 密码（无注册）；未来替换 SSO |
| 本地持久化 | demo `localStorage` | 演示状态可刷新保留；API 模式禁用 |

### 6.3 前端状态与数据流

```text
ApiLogin
  └─ loginApi(person, code)
      └─ POST /auth/login
          └─ loadApi()
              ├─ GET /me
              ├─ GET /me/views
              ├─ GET /tools
              ├─ GET /me/tools|favorites|reviews|notifications
              └─ adapters → hub.entries/notices
                  └─ computed library/mine/bookmarks
                      └─ Market / Detail / Workspace
```

- `hub`：`{uid, entries, notices, org, catalog, drafts}`。
- `Entry`：前端统一工具模型（名称/类型/作者/受众/统计/评论/来源/api 元数据）。
- API 模式不再写 localStorage；退出登录清空 `hub.entries/notices` 和详情缓存。
- 数字 `author` 是演示用户索引；API 适配器用 `p_lin/p_zhou/...` 映射到 0..9，未知人员回退 0。这是已知耦合。

---

## 7. 前端架构

### 7.1 页面与组件

| 组件 | 职责 | API 模式状态 |
|---|---|---|
| `App.vue` | 顶栏、导航、用户菜单、弹窗、主题 | 已接（登录/退出） |
| `ApiLogin.vue` | 预置账号 + 密码登录 | 已接 |
| `Market.vue` | 集市搜索/筛选/排序/贡献者侧栏 | 已接 |
| `Detail.vue` | 详情、外链/下载、收藏、评价 | 已接 |
| `Workspace.vue` | 我的发布/收藏/评价/审核 | 我的空间已接；审核仍是 demo |
| `Dashboard.vue` | 七类驾驶舱（演示） | 演示模式可用 |
| `ApiDashboard.vue` | 七类驾驶舱（API 模式） | 已接，支持视角切换/周期/方向 |
| `Administration.vue` | 组织/角色/审计（演示模式） | 演示模式可用 |
| `OrgAdmin.vue` | API 模式部门树/成员/新增子部门 | 已接 |
| `Rankings.vue` | API 模式排行榜（工具/贡献者/部门） | 已接 |
| `Approvals.vue` | API 模式审核中心 | 已接 |
| `Publish.vue` | 三步发布表单 | 已接（API 模式：草稿/附件/预览/提交/退回重提） |
| `DemoBar.vue` | 演示模式控制 | 仅 demo |
| `ApiLogin` 之外 | `CommandDeck`、`AreaPicker`、`ResourceCard` 等 | 通用 UI |

### 7.2 构建模式

| 命令 | env | 用途 |
|---|---|---|
| `npm run dev` | 默认 | 本地演示数据 |
| `npm run dev:api` | `.env.api-dev` | 页面登录 + 本地后端（5173 代理） |
| `npm run build` | 默认 | 单文件演示版 `dist/` |
| `npm run build:api` | `.env.api` | 根路径 API 版 `dist-api/`，`VITE_ALLOW_DEV_LOGIN=false` |
| `npm run build:deploy` | `.env.deploy` | 子路径 `/easyhub/api/v1`，测试登录页 `dist-deploy/` |

生产必须 `VITE_ALLOW_DEV_LOGIN=false`；公司 SSO 落地后替换 `ApiLogin` 的登录动作和后端 `/auth` 端点。

---

## 8. 并发、一致性与缓存

### 8.1 并发控制

| 机制 | 位置 | 说明 |
|---|---|---|
| `revision` + `If-Match` | 审批/版本/角色/部门等 | 客户端 ETag 与服务端当前 revision 比对，不匹配 412/409 |
| 行锁 | `services/locking.py` | `SELECT ... FOR UPDATE`；锁审批/工具/版本/角色/部门/交接 |
| 唯一约束 | DB | 收藏/评价/版本/积分因果/使用事实/应用名 |
| 幂等 PENDING/DONE | `middleware.py` | 同 key 并发只执行一次；120s 后可接管 stale |
| 积分 cause 抢占 | `score.py` | MySQL `ON DUPLICATE KEY` / SQLite/PG `ON CONFLICT` |
| 事务 | SQLAlchemy Session | 路由 commit；异常回滚由请求边界处理 |

### 8.2 缓存

- L1：每进程 `TTLCache`；L2：Redis；`cache_get/cache_set`。
- 写操作 `invalidate_cache` → Redis `INCR epoch`；缓存 key 内含 epoch。
- Redis 不可用：`build_cache` 降级 `MemoryCache`；`/ready` 显示 `memory`。
- 缓存 TTL 默认 15s；`as_of` 字段用于说明快照时间。
- **多 worker 限流不是共享的**；缓存已共享。

### 8.3 一致性边界

- 发布/审批/下载/积分在单库事务内；跨服务通知为同步写，没有 outbox。
- 分数按事实/时间归属，归属历史可追溯；冲销不删除原始记录。
- 统计是最终一致的缓存快照，不保证逐秒实时。

---

## 9. 性能与扩展

### 9.1 已做

- 驾驶舱/统计/排行 SQL 聚合；`metrics_sql`.
- 复合索引；批量序列化；`toolstats` 批量查询。
- Redis L2 + L1；写失效。
- 连接池/线程池；MySQL 读写索引。
- 健康检查、请求体上限、限流。
- 200 并发实测（MySQL + Redis，4 worker）：2484 请求、113.1 RPS、100%、P95 3.64s（2 vCPU/1.6 GiB + SSH 隧道）。

### 9.2 规模边界

| 项 | 当前 | 瓶颈/说明 |
|---|---|---|
| 单部门 400 人 | 已做夹具/查询 | 指标 SQL 可承受；前端集市分页仍 Python 过滤 |
| 200 并发 | 已跑通 | 2 核测试机 P95 3.64s；生产需 4-8 vCPU/8-16 GiB |
| 10k 工具 | 设计目标 | 集市 `visible_listed` 仍加载后 Python 过滤；建议后续受众物化/全文检索 |
| 100 万事实 | 未压测 | 需分区/预聚合/只读副本 |
| 多组织 | `org_id` 已隔离 | 无租户路由/独立库；需补路由和运维隔离 |

### 9.3 可扩展点

- `catalog.visible_listed` 改为 SQL/受众物化表；
- `metrics_sql` 增加日预聚合；
- 分页从 offset 改 keyset；
- 通知 outbox + worker；
- 限流接网关/Redis；
- 附件对象存储。

---

## 10. 安全设计

| 面 | 机制 | 当前状态 |
|---|---|---|
| 会话 | HttpOnly Cookie，DB 存 token 哈希，12h TTL | 已实现 |
| 密码/密钥 | 应用 key 只存 SHA-256，创建时返回一次 | 已实现 |
| 授权 | 任职 + 角色 + 范围 + 受众；审核人排除作者 | 已实现 |
| 下载 | 短期 grant + assignment 绑定 + 受众/摘要校验 | 已实现 |
| CSRF | SameSite=Lax + JSON 写；无独立 CSRF token | 基础 |
| CORS | 白名单 + credentials | 已实现 |
| 审计 | 操作者/范围/前后快照/request_id | 已实现 |
| 生产守卫 | 禁 dev/SQLite/insecure cookie/auto create/seed/wildcard CORS | 已实现 |
| SSO | 预置账号密码登录（PBKDF2）+ dev-login 仅本地 | **未实现，生产阻塞** |
| 文件扫描 | 仅扩展名/大小/SHA-256，无杀毒 | **未实现** |
| 限流 | 进程内固定窗口 | 多 worker 不共享 |
| 密钥管理 | env 文件/系统环境变量 | 需公司 secret manager |

---

## 11. 测试与验证架构

| 层 | 内容 | 数量/结果 |
|---|---|---|
| 单元/接口 pytest | 权限、发布、审批、下载、积分、统计、应用、缓存 | **65/65** |
| 前端规则测试 | access/catalog/dashboard/model/submission | **21/21** |
| 浏览器 E2E | Swagger 真实点击（32 用例，170 操作） | **32/32，76/90 操作** |
| 前端 API 模式 | 登录/集市/详情/收藏/评价/下载/我的空间/通知 | Playwright 实测 |
| MySQL | Alembic 29 表、规模夹具、200 并发 | 已跑通 |
| Redis | fakeredis TCP、L1/L2/epoch | 通过 |
| 负载 | `scripts/load_test.py` | 报告 `e2e/load_report.md` |

E2E 报告：`backend/e2e/report/report.html`；前端 API 截图：`backend/e2e/frontend-api-*.png`、`deployed-*.png`。

---

## 12. 已知债务与演进建议

### P0（生产阻塞）

1. **SSO 未实现**：当前是预置账号密码登录 + 本地 dev-login；必须接 OIDC/CAS/网关头。
2. **真实组织数据未自动导入**：`seed.py` 只是演示；需要 HR 导入。
3. **P0 前端页面已全部接入 API 模式**（驾驶舱、发布全流程、草稿箱、排行榜、审核中心、系统管理）；生产化缺口集中在 SSO、真实数据与基础设施。
4. **测试环境凭据/预置密码/演示数据不能复用**。

### P1（上线质量）

- 对象存储/病毒扫描（当前本地文件）。
- 通知 outbox、统计预聚合。
- 全局限流（网关/Redis）。
- MySQL TLS（跨网/云）。
- 可观测性：指标/追踪/告警。
- 审计/下载保留周期与合规。

### P2（规模化）

- 集市受众物化/全文检索/keyset 分页。
- 多组织路由/隔离。
- 大数据量分区/只读副本。
- 前端完整组件化/状态库（当前单 store 较大）。

---

## 13. 代码地图

```text
backend/app/
  main.py            app factory / middleware / error / ready
  config.py          settings + production guard
  database.py        engine / pool / WAL
  models.py          28 tables / indexes / constraints
  schemas.py         request DTOs
  serializers.py     response DTOs
  deps.py            current user / DB / settings
  security.py        session / app key hash
  middleware.py      request context / app log / idempotency
  limits.py          body limit / rate limit
  services/
    access.py        roles/scope/audience/reviewers
    orgtree.py       department tree/LCA
    metrics_sql.py   dashboard/stat/rank SQL
    score.py         ledger/cause/ownership
    cache.py         L1/L2/epoch
    locking.py       row locks
    toolstats.py     batch stats
    preview.py       one-time preview
    pagination.py    cursor
  routers/           auth/me/tools/.../mcp
backend/deploy/      Linux/Windows deployment + examples
backend/migrations/  Alembic
backend/tests/       pytest
backend/e2e/         Playwright Swagger suite/report

src/
  App.vue            shell/nav/dialog
  ApiLogin.vue       page login
  store.ts           reactive hub + actions
  api/client.ts      fetch/session/error/idempotency
  api/adapters.ts    backend DTO → Entry
  Market/Detail/Workspace/Dashboard/...
  model.ts           Entry/Hub/Review/audience types
  data.ts            demo fixtures
```

---

## 14. 结论

Easy Hub 当前是**模块化单体 + 关系型事实库 + 缓存加速 + 渐进式前端**的架构：

- 权限和受众判定集中在 access 层；
- 发布/审批/下载/积分通过状态机、唯一约束、行锁和幂等中间件保证一致性；
- 统计/驾驶舱通过 SQL 聚合和 Redis 缓存支撑规模；
- 前端用 API 适配器逐步替换演示数据，避免一次性重写；
- 生产化最大的缺口不是数据库，而是 **SSO、真实数据、未接前端页面和文件/通知基础设施**。

后续修改应优先保持：`org_id` 隔离、受众语义、账本不可变、幂等/ETag 约定和错误契约，避免在新增页面/接口时绕过这些边界。
