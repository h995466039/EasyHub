# Easy Hub 后端开发文档

> 面向后续维护者 / 公司 AI。架构与数据模型见 [`ARCHITECTURE.md`](./ARCHITECTURE.md)，生产部署见 [`PRODUCTION_DEPLOYMENT.md`](./PRODUCTION_DEPLOYMENT.md)，HTTP 契约见 [`前端接口文档.md`](./前端接口文档.md)。

---

## 1. 快速开始

### 1.1 本地开发（SQLite，最快）

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- Swagger：<http://127.0.0.1:8000/docs>
- 健康：`GET /api/v1/health`
- 就绪：`GET /api/v1/ready`（DB/缓存）
- 账号密码登录：`POST /api/v1/auth/login`，body `{"username":"linlan","password":"EasyHub@123"}`
- 开发登录（仅 dev）：`POST /api/v1/auth/dev-login`，body `{"person_id":"p_lin"}`

默认 `EASYHUB_DEV_MODE=true`、`EASYHUB_SEED_ON_START=true`，启动会自动建表并灌入演示数据。**生产必须关闭**。

### 1.2 MySQL + Redis（接近生产）

```powershell
$env:EASYHUB_DB_URL = "mysql+pymysql://easyhub:<db-password>@127.0.0.1:3306/easyhub?charset=utf8mb4"
$env:EASYHUB_REDIS_URL = "redis://:<redis-password>@127.0.0.1:6379/0"
$env:EASYHUB_AUTO_CREATE = "false"
$env:EASYHUB_SEED_ON_START = "false"
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8000 --workers 4
```

Redis 为空时自动使用进程内缓存；`/ready` 会显示 `cache: memory`。

### 1.3 常用命令

```powershell
python -m pytest -q                 # 后端测试
python -m ruff check app tests scripts e2e --select F,E9
python scripts\export_openapi.py    # 更新 openapi.json
python -m e2e.run_e2e               # Playwright + Swagger 验收
python scripts\seed_scale.py ...    # 规模夹具
python scripts\load_test.py ...     # 200 并发压测
```

预置账号（初始密码 `EasyHub@123`）：`shenjianing` 沈佳宁（数据通信维护部部长）、`liangchen` 梁晨（路由器维护部部长）、`zhouhe` 周禾（维护系统部部长）、`wangbowen` 王博文（DCN园区维护部部长）、`chenzihang` 陈子航（路由器维护部审核员）、`xuxinran` 许欣然（部门审核员）、`linlan` 林岚（员工/创作者）、`hechuan` 何川（应用负责人）、`zhaomin` 赵敏（平台运营）等 21 个。所有员工挂在一个主属部门下，部门树为 数据通信维护部 → 路由器维护部 / 维护系统部 / DCN园区维护部。完整账号与夹具见 `app/seed.py` 和 [`backend/README.md`](./backend/README.md) §2.1。

---

## 2. 目录与职责

```text
backend/
├─ app/
│  ├─ main.py            # create_app、lifespan、中间件、异常、路由
│  ├─ config.py          # Settings / 生产守卫
│  ├─ database.py        # engine / 连接池 / SQLite WAL
│  ├─ models.py          # 28 张表 / 索引 / 唯一约束
│  ├─ schemas.py         # 请求 DTO（extra=forbid）
│  ├─ serializers.py     # 响应 DTO
│  ├─ deps.py            # DB / 当前用户 / 设置
│  ├─ security.py        # session / app key 哈希
│  ├─ errors.py          # 统一错误 envelope
│  ├─ middleware.py      # request id / app log / idempotency
│  ├─ limits.py          # body limit / rate limit
│  ├─ constants.py       # 权限/受众/积分/指标定义
│  ├─ services/          # 领域服务
│  └─ routers/           # HTTP 路由
├─ migrations/           # Alembic
├─ tests/                # pytest
├─ e2e/                  # Swagger 浏览器验收
├─ scripts/              # export/seed/load
├─ deploy/               # 部署脚本/文档
├─ requirements.txt
├─ openapi.json
└─ ROADMAP.md
```

**分层规则**：

- 路由只做 HTTP：参数、权限、状态码、序列化。
- 领域规则放 `services/`；跨路由复用必须下沉到服务。
- 模型不直接返回给客户端；统一走 `serializers.py`。
- 不新增“万能 utils”；按领域放 `services/`。
- 所有业务表必须带 `org_id` 并在查询中显式过滤。

---

## 3. 一次请求的生命周期

```text
HTTP
 → CORS
 → RequestContextMiddleware（request_id、日志）
 → AppRequestLogMiddleware（有 X-App-Key 时记录）
 → BodyLimitMiddleware（413）
 → RateLimitMiddleware（429）
 → IdempotencyMiddleware（写请求/重放）
 → FastAPI route
     → Depends(get_db) / get_current_person / get_settings
     → schema 校验
     → access.* 权限
     → service/DB
     → serializer
     → db.commit()
 → 统一异常/响应
```

### 3.1 依赖

- `get_db`：请求级 Session，自动关闭；路由负责 commit。
- `get_current_person`：解析 `easyhub_session`；开发模式允许 `X-Dev-Person`；生产关闭。
- `get_settings`：配置单例。

### 3.2 提交与回滚

- 成功路径在路由末尾 `db.commit()`。
- 业务校验失败抛 `ApiError`，由处理器返回；请求结束时 Session 关闭，未提交事务回滚。
- 多步写必须在一个事务内；跨请求副作用（通知/缓存）接受最终一致。
- 不要在一个请求里对同一 Session 反复 commit 后继续依赖旧对象；需要时刷新。

---

## 4. 编码约定

### 4.1 Python

- Python ≥3.11，类型标注；禁止裸 `except:`。
- `from __future__ import annotations`。
- 命名：领域函数动词开头（`award`/`reverse`/`visible`），路由 `list_x`/`create_x`/`decide_x`。
- 时间统一 `now_utc()`；展示/聚合用 `settings.time_zone` 转换。
- ID 用 `new_id(prefix)`；不要手写自增。
- 状态字符串集中；**新增状态必须同时更新状态机、校验、序列化、测试**。

### 4.2 Pydantic

- 入参继承 `StrictModel`（`extra="forbid"`）。
- 字符串长度、枚举范围显式声明。
- 错误字段 `path` 与前端表单字段对齐。
- 不要直接把 ORM 对象当响应模型。

### 4.3 SQL / ORM

- ORM 查询必须带 `org_id`（组织表除外）。
- 避免循环内查询；用批量 `toolstats`/`person_map`/预加载部门树。
- 统计/驾驶舱优先 SQL 聚合（`services/metrics_sql.py`），不要 `facts_between` 后 Python 过滤。
- 写路径需要并发保护时用 `services.locking.lock_row` + revision/唯一约束。
- 复杂查询先在 MySQL 上 `EXPLAIN`；确认索引。

### 4.4 错误码

- 统一 `ApiError(status, code, message, fields=..., details=...)`。
- 4xx 业务错误必须带稳定 `code`（前端按 code 处理）。
- 不要泄露 SQL/堆栈/密钥。
- 404 用于“不可见”资源，避免 403 暴露存在性；权限不足且已确认存在可用 403。

---

## 5. 权限、任职与受众

### 5.1 三层模型

1. **人员-角色-任职**：`assignments` 决定“能做什么、在哪个范围”。
2. **部门范围**：`SELF` / `DEPARTMENT` / `ROOT`；是否含下级看 `include_descendants`。
3. **工具受众**：`tools.audience_mode` + `tool_versions.audience_mode` 决定“谁能看/下载”。

### 5.2 常用 API

```python
from app.services import access

department = access.primary_department(db, person)
access.require_active_employment(db, person)

assignment = access.require_permission(
    db,
    person,
    "tools.archive",
    assignment_id=request.headers.get("X-Assignment-Id"),
    department_id=tool.owner_dept_id,
)

visible = access.tool_visible(db, tool, person, department, departments)
version_ok = access.version_visible(db, tool, version, person, department, departments)
```

- `X-Assignment-Id`：多任职用户选择当前视角；管理页必需。
- `require_permission` 返回命中的 assignment；审计要记录它。
- 审核人：`access.reviewer_candidates` / `can_review`，作者/维护人/提交人排除。
- **新增权限**：加到 `constants.KNOWN_PERMISSIONS`，角色模板/seed 配好，路由调用，补测试。

### 5.3 受众实现

- `audience_departments`：计算目标部门集合。
- `department_visible_under`：单部门判断，优先传入已加载的 `departments` 避免 N+1。
- `OWNER_TREE` 依赖部门树 `path_ids` / 祖先计算；部门移动/改名后必须重新验证。
- 工具和版本两级受众都要满足；不要只检查工具。

---

## 6. 并发与一致性

### 6.1 什么时候需要什么

| 场景 | 手段 |
|---|---|
| 客户端重复提交 | `Idempotency-Key` + 幂等中间件 |
| 多端编辑同一对象 | `revision` + `If-Match` / ETag |
| 审批、发布、移交、角色/部门写 | 行锁 + revision |
| 收藏/评价/版本/应用名 | DB 唯一约束 + 冲突处理 |
| 积分重复入账 | `score_causes` 唯一 + 原子 claim |
| 并发回传使用事实 | `usage_facts` 两个唯一键 + `IntegrityError` 处理 |
| 多处汇总缓存 | Redis epoch 失效 |

### 6.2 行锁

```python
from app.services.locking import lock_row

approval = lock_row(db, Approval, approval_id)
```

- SQLite 忽略 `FOR UPDATE`；MySQL/PostgreSQL 有效。
- 锁顺序保持一致（先 approval，再 version/tool），避免死锁。
- 不要在锁内做网络/文件 IO。

### 6.3 幂等中间件

- 写请求（POST/PUT/PATCH/DELETE）必须带 `Idempotency-Key`；`/auth/*`、`/usage-events` 跳过。
- 记录 `PENDING` → route → `DONE` + 响应；同 key 同 body 重放，不同 body 409。
- 失败 5xx 删除记录；4xx 保留。
- 客户端每次用户操作生成新 key，不要复用。

### 6.4 积分账本

- 先 `_claim_cause`，成功才写正分；冲销先 `_close_cause`，再写负分。
- 不允许直接 UPDATE/DELETE `score_entries`。
- 新增积分原因必须：
  - 加到 `constants.SCORE_RULE_V1`；
  - 定义稳定 `cause_id`（含必要维度）；
  - 处理撤销/重开；
  - 测试并发/重复调用。

### 6.5 缓存

```python
from app.services.cache import cache_get, cache_set, invalidate_cache

hit = cache_get(request.app, cache_key)
if hit is None:
    hit = build()
    cache_set(request.app, cache_key, hit, settings.cache_ttl_seconds)
```

- key 必须包含用户/筛选/范围等影响结果的维度。
- 写操作调用 `invalidate_cache(app)`；不要只清本地。
- 缓存值必须可 JSON 序列化（`default=str` 兜底）。
- Redis 故障会自动降级；`/ready` 暴露 `memory`，监控要告警。
- 不要把权限判定结果缓存成跨用户共享值。

---

## 7. 响应与序列化

- `serializers.py` 是唯一线格式出口；字段改名会影响前端。
- 列表统一 `{items,next_cursor,total?}`；游标与筛选上下文绑定。
- 详情带 `revision`/`etag`，写接口使用 `If-Match`。
- 统计类返回 `value/numerator/denominator/sample_size/data_status/reason`。
- 时间统一 ISO 8601 带时区；空值用 `null`，不要空字符串。
- 不在响应里返回密钥、内部路径、SQL、原始堆栈。

---

## 8. 新增能力配方

### 8.1 新增一张表/字段

1. 在 `models.py` 加模型/列/索引/唯一约束；业务表带 `org_id`。
2. 生成迁移：
   ```powershell
   $env:EASYHUB_DB_URL="sqlite:///./var/dev.db"; python -m alembic revision --autogenerate -m "add xxx"
   ```
3. 打开迁移检查：类型、nullable、索引、MySQL 兼容性；必要时手改。
4. `alembic upgrade head`；在 SQLite 和 MySQL 各跑一次。
5. 更新 `ARCHITECTURE.md` 表结构；补迁移测试/DDL 测试。
6. 不要修改已发布迁移；新增 revision。

### 8.2 新增接口

1. `schemas.py` 加入参（`StrictModel`）。
2. `routers/<domain>.py` 加路由；权限在写/读前调用 `access.*`。
3. 领域逻辑放 `services/`；路由不写复杂业务。
4. 返回 serializer；列表用 `pagination`。
5. 写接口检查 `If-Match`/幂等；审计 `audit.record`；通知 `notify`。
6. 加 pytest：成功/未授权/越权/重复/并发/边界。
7. `python scripts/export_openapi.py` 更新 `openapi.json`。
8. 前端接口文档若变更，同步更新。

### 8.3 新增权限

1. `constants.KNOWN_PERMISSIONS`。
2. seed/角色策略（生产由真实角色导入，不要只改 seed）。
3. 路由调用 `access.require_permission`。
4. 视角/模板能力 `TEMPLATE_CAPABILITY` 如适用。
5. 测试：有权限、无权限、跨部门、失效任职。

### 8.4 新增指标

1. `constants.METRIC_DEFINITIONS` 定义 label/definition/source/dedup。
2. `services/metrics_sql.py` 写 SQL 聚合（或 `metrics.py` 回退）。
3. `dashboards` / `statistics` / `rankings` 映射。
4. 低样本/`data_status` 处理。
5. 测试分母、去重、空数据、权限范围。

### 8.5 新增应用 scope

1. `constants.APP_SCOPES`。
2. `applications.py` 的 grant/工具可见性/下载检查。
3. `app_request_logs` 中间件已自动记录。
4. 测试：无 scope 403、受众外 404、撤销后拒绝、key 轮换。

### 8.6 新增通知

- `services/notify.notify(...)` 当前同步写。
- 生产高可靠需 outbox：同一事务写 outbox，worker 消费；不要先改 API 形态。
- 目标 `target_type/target_id` 必须能在前端跳转。

---

## 9. 测试

### 9.1 pytest 结构

```python
def test_something(api, app):
    api.login("p_lin")
    response = api.post("/tools", json={...})
    assert response.status_code == 201
```

- `app` fixture：临时 SQLite + seed；
- `client`：TestClient 生命周期（触发建表/seed）；
- `Api`：登录、自动 Idempotency-Key、便捷 get/post/put/patch/delete。
- 直接 DB 断言：`app.state.session_factory()`。

### 9.2 必须覆盖

- 成功路径；
- 401/403/404/409/412/422；
- 任职失效/跨部门/受众外；
- 重复请求/幂等重放/同键不同 body；
- 并发积分/使用事实（至少唯一约束）；
- 统计分母/低样本；
- 迁移/DDL（MySQL 方言）。

### 9.3 E2E 与负载

- `python -m e2e.run_e2e`：Playwright 真实点击 Swagger；报告在 `e2e/report/`。
- `seed_scale.py` + `load_test.py`：MySQL/Redis 200 并发；报告 `e2e/load_report.md`。
- E2E 是 API 契约验收，不是产品页面验收；前端页面需单独 Playwright。

---

## 10. 调试与运维

- `X-Request-Id` 贯穿日志；审计 `request_id` 可关联。
- `/ready` 检查 DB/缓存；`/health` 只检查进程。
- `EASYHUB_LOG_REQUESTS=true` 打请求摘要（不要打 body/密钥）。
- MySQL 慢查询：`SHOW PROCESSLIST`、`EXPLAIN`、索引；连接池耗尽看 `QueuePool` 超时。
- Redis 不可用：`/ready` 变 `memory`；检查 URL/TLS/密码。
- 迁移失败：先备份；不要在生产 `downgrade` 未知迁移。
- 生产配置自检：
  ```bash
  python -c "from app.config import Settings; Settings.from_env().validate(); print('ok')"
  ```

---

## 11. 性能与安全检查表

提交前自问：

- [ ] 查询是否带 `org_id`？
- [ ] 是否引入循环查询/N+1？能否批量/预加载？
- [ ] 统计是否在 SQL 聚合，而非加载全部事实？
- [ ] 新增过滤/排序是否有索引？
- [ ] 是否缓存了用户相关数据？key 是否含用户/范围？
- [ ] 写操作是否考虑幂等/并发/revision/行锁？
- [ ] 是否写审计/通知？失败是否影响主事务？
- [ ] 是否泄露不可见资源（403 vs 404）？
- [ ] 是否在响应中返回内部字段/密钥？
- [ ] 是否更新迁移、OpenAPI、架构文档、测试？

---

## 12. 未来演进建议

### P0

1. **SSO**：`/auth/sso/login` + `/callback`，复用 `create_session`；生产禁 dev-login。
2. **真实组织数据导入**：HR/组织系统 → `organizations/departments/persons/memberships/roles/assignments`。
3. **前端未接页面**：驾驶舱、排行、审核、管理、发布若上线必须补后端字段/测试。

### P1

- 对象存储 + 病毒扫描：抽象 `ArtifactStorage`，本地实现 + S3/MinIO 实现。
- 通知 outbox + 后台消费者。
- 全局限流：Redis/网关；当前 `limits.py` 是进程内。
- MySQL TLS：`database.py` 增加 PyMySQL SSL 参数。
- 指标预聚合/只读副本。

### P2

- 集市受众物化表 / 全文检索 / keyset 分页。
- 多组织路由与隔离部署。
- MCP 完整会话/流式/应用密钥授权。
- 审计/下载保留策略与合规导出。

### 不要做

- 不要为了“微服务”拆分成多个服务；当前模块化单体更合适。
- 不要让路由直接拼 SQL/返回 ORM。
- 不要绕过 `access`/`org_id`/`audience` 做“临时查询”。
- 不要把演示 seed/访问码/dev-login 带进生产。

---

## 13. Definition of Done

- [ ] 代码通过 `ruff`、`pytest`；
- [ ] 新表有 Alembic 迁移并在 SQLite + MySQL 验证；
- [ ] 新接口有权限/边界/幂等/并发测试；
- [ ] OpenAPI 已导出，前端契约同步；
- [ ] `ARCHITECTURE.md`/本文件更新；
- [ ] 审计/指标/缓存失效考虑；
- [ ] 生产配置自检通过；
- [ ] 若涉及前端，补前端 API/页面测试。
