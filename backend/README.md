# Easy Hub 后端（Python / FastAPI）

按 [前端接口文档](../前端接口文档.md) 的 v1 联调契约实现的本地试点后端。业务规则以 [spec.md](../spec.md) 为准；本实现覆盖组织与任职、工具发布与审批、下载分发、收藏评价、通知、驾驶舱、统计、排行、积分账本、审计、用量回传和只读 MCP 入口。

架构与数据模型见 [../ARCHITECTURE.md](../ARCHITECTURE.md)，后端开发规范见 [../BACKEND_DEVELOPMENT.md](../BACKEND_DEVELOPMENT.md)。

> 当前定位：**本地试点 + MySQL/Redis 生产基线**。SQLite 仍只用于开发；生产走 MySQL/Alembic/多 worker + Redis 缓存。企业 SSO、真实文件扫描、对象存储和 Outbox 仍未接入，详见文末「与生产化的差距」。
>
> 后续优先级、已确认的正确性缺陷与新特性建议见 [ROADMAP.md](./ROADMAP.md)。

---

## 0. 已部署测试环境

- 公网：<http://47.100.94.128/easyhub/>（页面登录：演示账号 + 访问码，后续替换公司 SSO）
- 架构：Nginx 子路径 → FastAPI systemd（127.0.0.1:8000，1 worker）→ MySQL 8.0.46 / Redis 7
- 前端：`dist-deploy` 单文件，API base `/easyhub/api/v1`
- 这是测试/演示部署（HTTP + 页面演示登录），**不是生产 SSO**；生产安全边界见 §8。
- 复现/迁移步骤见 [deploy/linux.md](./deploy/linux.md)。
- **正式生产部署前必须阅读 [../PRODUCTION_DEPLOYMENT.md](../PRODUCTION_DEPLOYMENT.md)**：含 SSO 接入、必改代码/配置、真实数据导入、未接前端页面和验收清单。

---

## 1. 快速启动

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

或直接运行 `.\run.ps1`（自动建虚拟环境、安装依赖并启动）。

- API 基址：`http://127.0.0.1:8000/api/v1`
- Swagger：<http://127.0.0.1:8000/docs>
- OpenAPI 3.1：`/api/v1/openapi.json`，仓库内另存 [openapi.json](./openapi.json)（78 条路径）
- 健康检查：`GET /api/v1/health`

首次启动自动建表并写入演示夹具：

- SQLite：`backend/var/easyhub.db`
- 附件与种子文件：`backend/var/storage/`
- 重置：停止服务后删除 `backend/var/`，再启动即可重新播种。

环境变量见 [.env.example](./.env.example)。常用项：

| 变量 | 默认 | 说明 |
|---|---|---|
| `EASYHUB_DEV_MODE` | `true` | 本地登录开关；生产必须关闭 |
| `EASYHUB_TIME_ZONE` | `Asia/Shanghai` | 组织报表时区 |
| `EASYHUB_MAX_UPLOAD_BYTES` | `10485760` | 附件上限，不要沿用 Demo 的 1 MB |
| `EASYHUB_LOW_SAMPLE_THRESHOLD` | `5` | 跨部门对标隐藏阈值 |
| `EASYHUB_SEED_ON_START` | `true` | 空库是否自动播种 |

---

## 2. 本地身份与夹具账号

生产由同源网关完成企业 SSO。本地试点提供：

```http
POST /api/v1/auth/dev-login
Content-Type: application/json

{"person_id": "p_zhou"}
```

成功后返回 `HttpOnly` 会话 Cookie（`easyhub_session`），并在 `GET /api/v1/auth/session`、`GET /api/v1/me` 中返回员工与视角。`EASYHUB_DEV_MODE=false` 时该入口返回 404。

本地开发也可在请求头携带 `X-Dev-Person: p_zhou`（仅 dev 模式），便于 curl / 脚本联调。**两种方式都不是生产登录方案。**

### 2.1 示例人员

| `person_id` | 姓名 | 主属 | 关键任职 |
|---|---|---|---|
| `p_lin` | 林岚 | 研发部 | 员工 + 创作者；`t_sheet`、`t_report`、`t_code` 作者 |
| `p_zhou` | 周禾 | 运营部 | 员工 + 团队负责人（运营部） |
| `p_wang` | 王博文 | 财务部 | 员工；未获任何指定共享，用于隔离对照 |
| `p_chen` | 陈子航 | 工具组 | 域管理员（研发部及下级） |
| `p_xu` | 许欣然 | 运营部 | 域管理员（全组织） |
| `p_shen` | 沈佳宁 | 研发部 | 部门管理员（全组织） |
| `p_liang` | 梁晨 | 研发部 | 团队负责人（研发部及下级 + 运营部，兼任两个范围） |
| `p_sun` | 孙悦 | 运营部 | 员工；`t_excel`、`t_pdf` 作者 |
| `p_zhao` | 赵敏 | 财务部 | 平台运营 |
| `p_qi` | 齐远 | 工具组 | 员工；`t_json`、`t_log` 作者 |
| `p_he` | 何川 | 研发部 | 应用负责人（`app_1`） |
| `p_new` | 新同事 | 未分配 | 用于验证待分配页与禁止投稿 |

任职 ID：`a_self_<person_id>`（个人）、`a_lin_creator`、`a_zhou_ops`、`a_liang_dev`、`a_liang_ops`、`a_chen_review`、`a_xu_review`、`a_shen_admin`、`a_zhao_platform`、`a_he_app`。

### 2.2 示例工具

| `tool_id` | 名称 | 类型 | 作者 / 所属 | 受众 |
|---|---|---|---|---|
| `t_sheet` | 表格合并助手 | UTILITY | 林岚 / 研发部 | 指定研发部 + 运营部，含文件 `v_12` |
| `t_report` | 智能周报助手 | SKILL | 林岚 / 研发部 | 仅研发部，HTTPS 外链 |
| `t_json` | JSON 格式化 | UTILITY | 齐远 / 工具组 | 工具组及下级 |
| `t_excel` | Excel 批量处理 | SCRIPT | 孙悦 / 运营部 | 仅运营部 |
| `t_figma` | Figma MCP | MCP | 梁晨 / 研发部 | 全组织，5 条评价（均分 4.6） |
| `t_code` | 代码审查助手 | SKILL | 林岚 / 研发部 | 仅研发部，含一条退回草稿 |
| `t_pdf`、`t_log` | PDF 工具箱、日志整理脚本 | UTILITY / SCRIPT | 运营部、工具组 | 仅本部门 |
| `t_pending` | 报表自动推送 | SCRIPT | 孙悦 / 运营部 | 待审批（跨部门），审批任务 `ap_19` |
| `t_draft` | 门店数据清洗 | UTILITY | 林岚 / 研发部 | 本人草稿 |

夹具包含两次 `/ 三人` 下载、收藏、评价、首次使用与 `v1` 积分账本，使驾驶舱、趋势、排行和账本都有可核对数据。

---

## 3. 请求与响应约定

### 3.1 通用

- JSON 字段 `snake_case`；时间为带组织偏移的 RFC 3339，数据库按 UTC 存储。
- 列表：`{items, next_cursor, total?}`；`limit` 默认 20、最大 100；游标绑定筛选与授权上下文，变更条件后需从第一页重取。
- 成功直接返回对象：创建 `201`、查询/更新 `200`、异步受理 `202`、无响应体 `204`。
- 错误统一为：

```json
{
  "code": "REVISION_MISMATCH",
  "message": "该记录已更新，请重新加载后确认。",
  "request_id": "req_8b6f1a2c",
  "fields": [{"path": "display_name", "message": "请重新核对名称"}],
  "details": {"blockers": {"active_members": 3}}
}
```

`fields` 用于表单定位，`details` 用于阻塞项计数等结构化补充。`X-Request-Id` 会回传，未提供时服务端生成。

### 3.2 写操作必须携带 `Idempotency-Key`

除 `/auth/*` 与 `/usage-events`（按 `event_id` 去重）外，所有 `POST / PUT / PATCH / DELETE` 都必须携带：

```http
Idempotency-Key: 6b760e63-4d3f-4bf1-9159-005250da2bc5
```

- 同键同内容：返回第一次的状态码与响应体，并带 `Idempotency-Replayed: true`。
- 同键不同内容：`409 IDEMPOTENCY_KEY_REUSED`。
- 缺少：`400 IDEMPOTENCY_KEY_REQUIRED`。

### 3.3 ETag 与 `If-Match`

修改已有对象时必须携带目标对象最新 `ETag`（含双引号，如 `"7"`）：

```http
If-Match: "7"
```

- 缺少：`428 PRECONDITION_REQUIRED`
- 过期：`412 REVISION_MISMATCH`

对象 ETag 来自其 `revision`。详情响应同时返回 `ETag` 响应头与（多数情况下）`etag` 字段。目录类对象（领域、部门目录）使用修订号汇总生成的目录 ETag。

### 3.4 `X-Assignment-Id`

驾驶舱、审批、统计、审计、组织/角色/领域管理、工具生命周期写操作必须携带当前页面的有效任职 ID：

```http
X-Assignment-Id: a_zhou_ops
```

服务端重新校验：任职属于本人、未过期、角色有效、目标在范围内、且角色包含所需动作。缺失时返回 `400 ASSIGNMENT_REQUIRED`。个人资源浏览（如 `/tools`）使用员工**主属部门**判定受众，不继承管理范围。

### 3.5 应用接入

`POST /usage-events` 不接受浏览器会话，使用核准应用的密钥：

```http
POST /api/v1/usage-events
X-App-Key: eh_demo_app_key_1
```

夹具应用 `app_1`（报表自动化，研发部，负责人 `p_he`）的演示密钥即上值，**仅用于本地**。事件按 `(org_id, app_id, event_id)` 与 `(org_id, tool_id, execution_id, type)` 双重去重；冲突返回 `409 EVENT_CONFLICT` / `409 EXECUTION_CONFLICT`。

---

## 4. 已实现接口

`/api/v1` 下 78 条路径，全部出现在 OpenAPI 中。按《前端接口文档》章节：

| 文档章节 | 接口 |
|---|---|
| §3 登录上下文 | `GET /me`、`GET /me/views`，另有 `POST /auth/dev-login`、`POST /auth/logout`、`GET /auth/session` |
| §4.1 工具集市 | `GET /tools`（`q/kind/domain_id/owner_dept_id/sort/author_id/tag/min_rating/limited_only/include_facets/cursor/limit`） |
| §4.2 领域 | `GET/POST /domains`、`PATCH /domains/{id}`、`PUT /domains/order`、`POST /domains/{id}/migration-preview`、`POST /domains/{id}/migrate-and-delete` |
| §5 驾驶舱/统计 | `GET /dashboards/{template_key}`（personal/creator/department/organization/operations/platform/application）、`GET /statistics`、`GET /me/contributions` |
| §6 发布 | `POST /tools`、`POST /tools/{id}/versions`、`GET /me/drafts`、`GET/PATCH/DELETE /versions/{id}`、`POST /artifacts`、`GET /artifacts/{id}`、`POST /versions/{id}/submit-preview`、`POST /versions/{id}/submit` |
| §7 详情与互动 | `GET /tools/{id}`、`GET /tools/{id}/versions`、`POST /tools/{id}/downloads`、`GET /downloads/{id}/content`、`POST /tools/{id}/link-opens`、`PUT/DELETE /tools/{id}/favorite`、`GET /tools/{id}/reviews`、`PUT/DELETE /tools/{id}/reviews/me` |
| §8 我的空间/消息/审批 | `GET /me/tools`、`/me/favorites`、`/me/reviews`、`/me/recent-tools`、`/me/notifications`、`PUT /me/notifications/{id}/read`、`POST /me/notifications/read-all`、`GET /approvals`、`GET /approvals/{id}`、`POST /approvals/{id}/decision`、`POST /tools/{id}/archive`、`POST /tools/{id}/suspend`、`POST /tools/{id}/transfers`、`POST /transfers/{id}/confirm` |
| §9 排行与积分 | `GET /rankings`（`entity=tool/person/department`）、`GET /score-rules/{version}` |
| §10 组织与调岗 | `GET/POST /departments`、`PATCH /departments/{id}`、`GET /departments/{id}/members`、`GET /assignments`、`POST /departments/{id}/move-preview`、`/move`、`/deactivate`、`POST /memberships`、`POST /memberships/{id}/transfer-preview`、`/transfer` |
| §11 角色与审计 | `GET/POST /roles`、`GET /roles/{id}/rename-impact`、`PATCH /roles/{id}/display-name`、`POST /roles/{id}/clone`、`PUT /roles/{id}/policy`、`POST /roles/{id}/disable`、`POST /assignments`、`POST /assignments/{id}/revoke`、`GET /audits` |
| §12 开放接入 | `POST /usage-events`、`GET /meta`、`POST /mcp`（根路径，不是 `/api/v1`） |

`GET /meta` 返回前端需要的类型、模板、权限键、上传策略与字段长度约束，避免把客户端限制当成正式契约。

---

## 5. 关键规则落点

- **受众可见性**：`OWNER_ONLY` 仅资产部门直接成员；`OWNER_TREE` 资产部门及下级；`SELECTED` 资产部门 + 指定部门（不含其下级）；`ORG` 全组织。所有列表、详情、版本、下载、浏览、分面、榜单都先按当前身份过滤再分页/统计。
- **审核范围**：按受众集合求最近公共祖先；审核人必须有 `release.review` 且一条任职覆盖全部拟分发范围；排除创建者、提交者、当前维护人；找不到时审批任务为 `UNASSIGNED`。
- **发布**：草稿仅本人（维护人）可见；来源 FILE/URL 互斥；附件必须通过检查；`semver` 三段递增且同工具唯一；提交必须使用未过期的预览凭据；主属变化必须重新预览并确认归属。
- **下载**：申请只产生短时引用，不计下载；`GET /downloads/{id}/content` 成功传输后才写入 `DOWNLOAD_COMPLETED`，同一分发会话只计一次；过期 `410 DOWNLOAD_EXPIRED`，工具下架/归档使未兑换引用失效。
- **评价与收藏**：一人一工具一条有效评价；跨版本不新增样本；4/5 星才给好评分，降星或撤销按原账冲销；收藏是目标状态幂等，取消时反向记账；作者/当前维护人不能自评或自收藏。
- **积分 `v1`**：首发 +20（终身一次）；首次有效使用 +1（每工具/每人，非作者且非当时维护人）；有效收藏 +2；4/5 星好评 +3。冲销记在动作发生期间，保留原受益人、部门与原因；账本带 `rule_version` 与 `reversal_of`。
- **事件口径**：使用事实同时保存事件时点的提供方部门与消费方部门快照；订阅类指标不把提供方与消费方次数相加；父部门按人员 ID 重新去重；迟到超过 7 天进入 `pending_review`，不直接计分。
- **角色改名**：只改显示名、比较键、修订与审计；`role_id`、权限、模板、任职和范围不变；NFKC + 空白压缩 + 大小写折叠后组织内唯一（停用角色参与）；历史审计使用事件时名称。
- **组织与调岗**：移动前预览影响并禁止自环/移入后代；有成员、子部门、任职、资产、应用或待办时 `409 DEPENDENCIES_REMAIN`；调岗按同一生效点关闭旧主属、开启新主属，额外任职/应用/维护项必须逐项决定。
- **移交**：交出方与接收方分别确认后生成新范围审核任务；审核通过才切换归属与受众；旧受众不会自动继承新受众。
- **排名与隐私**：均分排序用未舍入值；口碑榜至少 5 条有效评价；主指标相同按 `1、2、2、4` 并列；跨部门分组不足阈值时隐藏数值、名次、样本与可反推合计。
- **数据质量**：分母为零、未接入、低样本分别返回 `null` + `not_connected` / `suppressed` / `not_applicable`，不伪造 0。

---

## 6. 测试

```powershell
cd backend
$env:PYTHONPATH = (Get-Location).Path
python -m pytest
python scripts\smoke_flow.py
```

当前 **65 个 pytest** 用例，覆盖：

- 身份、主属、待分配、财务部隔离、OWNER_TREE、分面/排序/游标绑定
- 下载计数一次、过期、他人引用、外链拒绝、下架撤回
- 收藏幂等与冲销、评价 5→4→3→撤销、自评禁止、`If-Match` 428
- 建稿→附件→预览→提交→独立审核→上架、退回必须原因、重复终态
- 自审排除、幂等重放/冲突、归档下架、附件类型
- 角色改名校验/并发/审计、部门创建/移动/停用依赖、调岗逐项处理、最后管理路径保护
- 七类驾驶舱、方向切换、低样本隐藏、统计分子分母、OpenAPI
- 用量事件双重去重、受众拒绝、迟到待核查、首次使用计分、MCP 初始化/列表/调用/拒绝
- 移交双方确认后审批生效
- 非法时间字符串、审计 `from` 参数等边界返回 422，不返回 500

`scripts/smoke_flow.py` 使用独立数据库跑一遍完整人工流程，输出 PASS/FAIL。

### 6.1 浏览器验收（Playwright）

前端 Vue 仍是本机 Demo、尚未接 HTTP，所以后端当前的真实浏览器界面是 Swagger UI。Playwright 通过 `Try it out → 填表 → Execute` 真实点击每个操作，并在浏览器请求层注入 `Idempotency-Key`、`X-Assignment-Id`、`If-Match`，模拟前端请求层。

```powershell
cd backend
python -m e2e.run_e2e                 # 全量：32 个用例、170 次真实执行
python -m e2e.run_e2e CAT DASH        # 只跑集市/驾驶舱能力子集
```

- 自动在 `127.0.0.1:8031` 启动一次性 SQLite 服务，运行完自动停止。
- 报告：`e2e/report/report.html`、`report.md`、`report.json`；每个用例一张 Swagger 响应截图。
- 覆盖率：**76/90 个 Swagger 操作**被真实点击（原有 76 个全覆盖）；新增的 14 个开放平台操作由 `tests/test_applications.py` 覆盖。下载用例点击 “Download file” 并校验落盘文件 SHA-256/大小。
- 最终结果：**32/32 通过**，非预期控制台错误 0，页面错误 0，请求失败 0；13 条控制台 4xx 均为负向用例的预期响应。

报告里同时记录了本轮浏览器测试发现并修复的两个边界缺陷（`read-all` 非法 `through` 的 500、审计 `from` 参数被忽略）。

### 6.2 200 并发负载（MySQL 8 + Redis）

```powershell
# 本机测试时通过 SSH 隧道访问远端 127.0.0.1:3306/6379
ssh -L 13306:127.0.0.1:3306 -L 16379:127.0.0.1:6379 <user>@47.100.94.128

cd backend
python scripts\seed_scale.py --db-url "mysql+pymysql://user:<pwd>@127.0.0.1:13306/easyhub?charset=utf8mb4" --users 400 --tools 1000 --facts 100000
python scripts\load_test.py --db-url "mysql+pymysql://user:<pwd>@127.0.0.1:13306/easyhub?charset=utf8mb4" --concurrency 200 --duration 20 --workers 4
```

- 夹具：400 名员工、1000 个已上架工具、1000 条评价/收藏、10 万条使用事实。
- 环境：远程 MySQL 8.0.46 + Redis 7（47.100.94.128，2 vCPU / 1.6 GiB，buffer pool 64 MB），SSH 隧道接入；uvicorn 4 workers，连接池 15+5/worker，预热 5 轮。
- 测试通过 SSH 隧道（本机 `127.0.0.1:13306/16379` → 远端 `127.0.0.1:3306/6379`）；MySQL/Redis 均只监听 127.0.0.1，公网 3306/6379 未暴露。生产可把 API 部署到同机/同内网，或按安全要求单独开放端口。
- 结果：**2484 请求、113.1 RPS、成功率 100%、P50 1.52 s、P95 3.64 s、P99 4.78 s**。
- 首轮 5+5 连接池在 200 并发下超时；扩到 15+5 并预热后 0 错误。P95 3.64 s 仍未达到 spec 2 s 目标，主要受 2 核/1.6G 远端和 SSH 隧道往返限制；生产同机房 MySQL 应复测。
- SQLite 仍只用于本地开发；200 并发的 SQLite 结果（1224 请求/74.1 RPS/P95 4.9 s）仅作对照。
- 生产路径：原生 MySQL 8 + `alembic upgrade head` + 4-8 个 uvicorn worker + Redis 缓存，Windows 任务计划自启，IIS/Nginx 终止 TLS；完整步骤见 [deploy/README.md](./deploy/README.md)。本机没有 MySQL，未能实测 MySQL 的 200 并发数字；负载脚本支持 `--db-url` 与多 worker，可在目标环境复跑：

```powershell
python scripts\seed_scale.py --db-url "mysql+pymysql://user:pass@47.100.94.128:3306/easyhub?charset=utf8mb4" --users 400 --tools 1000 --facts 100000
python scripts\load_test.py --db-url "mysql+pymysql://user:pass@47.100.94.128:3306/easyhub?charset=utf8mb4" --concurrency 200 --duration 30 --workers 4
```

### 6.3 开放平台应用（ApplicationGrant）

- `POST /applications` 登记应用，**API key 只在创建/轮换时返回一次**；`POST /applications/{id}/rotate-key` 轮换。
- `POST /applications/{id}/grants` 授权 scope（`tools.read`/`tools.download`/`usage.write`/`statistics.read`）与受众；`POST /grants/{id}/revoke` 撤销。
- 应用侧调用带 `X-App-Key`：`GET /applications/{id}/tools`、详情、版本、`POST .../downloads`；下载内容可带 `X-App-Key`，委托用户用 `X-Delegated-Person`。
- 每次应用请求写入 `AppRequestLog`；应用工作台展示请求数/成功率/P95，不再返回 `not_connected`。
- 这些接口由 `tests/test_applications.py` 覆盖（创建/轮换/授权/撤销/列表/详情/版本/下载/日志/指标）。

---

## 7. 代码结构

```
backend/
├─ app/
│  ├─ main.py             # create_app、异常映射、CORS、中间件、/health、/ready
│  ├─ config.py           # EASYHUB_* 配置、生产守卫
│  ├─ database.py         # SQLAlchemy engine、MySQL 池、SQLite WAL
│  ├─ models.py           # 组织、任职、工具、版本、审批、账本、审计等
│  ├─ middleware.py       # 请求 ID、幂等 PENDING/DONE、Redis 缓存失效
│  ├─ limits.py           # 请求体上限、登录/读/写限流
│  ├─ deps.py             # 会话、DB、设置依赖
│  ├─ errors.py           # 统一错误体
│  ├─ schemas.py          # 请求体（extra=forbid）
│  ├─ serializers.py      # 卡片、详情、版本、审批、通知等线格式
│  ├─ seed.py             # 验收夹具
│  ├─ services/
│  │  ├─ access.py        # 任职、视角、受众、审核人
│  │  ├─ orgtree.py       # 部门树/LCA
│  │  ├─ metrics.py       # 指标定义与 Python 回退
│  │  ├─ metrics_sql.py   # 驾驶舱/统计/排行的 SQL 聚合
│  │  ├─ cache.py         # 进程内 L1 + Redis L2 / 全局 epoch
│  │  ├─ locking.py       # MySQL 行锁
│  │  ├─ score.py         # 账本、ScoreCause 并发唯一、冲销
│  │  ├─ preview.py       # 预览凭据
│  │  ├─ toolstats.py     # 批量卡片统计
│  │  └─ ...              # 审计、通知、分页、前置条件、校验
│  └─ routers/            # auth/me/tools/downloads/domains/org/roles/
│                         # audits/publishing/approvals/dashboards/
│                         # rankings/statistics/usage/mcp
├─ scripts/               # smoke_flow.py、seed_scale.py、load_test.py、export_openapi.py
├─ tests/                 # pytest（65 个用例）
├─ e2e/                   # Playwright 浏览器验收与报告
│  ├─ cases.py            # 32 个能力用例
│  ├─ driver.py           # Swagger UI 点击/断言/下载校验
│  ├─ server.py           # 一次性后端进程
│  ├─ report.py           # HTML/Markdown/JSON 报告
│  └─ report/             # report.html、report.md、screenshots/
├─ deploy/                # Windows 原生部署（任务计划、PG 初始化、备份、Nginx/IIS）
│  ├─ easyhub.env.example
│  ├─ run-api.ps1
│  ├─ install-api-task.ps1
│  ├─ install-backup-task.ps1
│  ├─ bootstrap-mysql.ps1
│  ├─ backup-mysql.ps1
│  ├─ check-health.ps1
│  ├─ nginx-easyhub.conf
│  └─ iis-web.config
├─ migrations/            # Alembic 初始迁移 + 应用授权/日志迁移
├─ openapi.json           # 导出的 OpenAPI 3.1
├─ requirements.txt
└─ run.ps1
```

---

## 8. 与生产化的差距

以下不是「已实现」声明，而是上线前必须处理的边界：

1. **身份与安全**：本地 `dev-login` / `X-Dev-Person` 只是联调便利；生产应关闭 `EASYHUB_DEV_MODE`，由同源网关完成 SSO、CSRF、会话轮换和可信下载域校验。
2. **文件检查**：当前按扩展名、大小、非空和 SHA-256 同步判定为 `PASSED`，没有真实杀毒/沙箱扫描。生产必须接入隔离扫描、超时重试和失败替换流程。
3. **数据库**：本地仍可用 SQLite；生产必须 MySQL 8。已提供 Alembic、连接池、行锁、`ScoreCause` 唯一因果、复合索引；但并非所有写路径都改成了条件 UPDATE，超高频同对象写仍需在目标库做并发压测。
4. **多实例与队列**：幂等占位、行锁已可跨 worker 生效；Redis 已接共享缓存和全局失效。限流仍是每进程内存，通知/搜索索引/统计投影尚未拆成 outbox/后台消费者。
5. **应用工作台/请求日志**：`ApplicationGrant`、应用密钥轮换、授权/撤销、应用侧工具浏览/版本/下载、`AppRequestLog` 已实现；应用工作台的请求量/成功率/P95 已接日志。仍缺配额/限流、委托用户全链路、应用请求异常队列。
6. **MCP**：实现了 `initialize`、`tools/list`、`tools/call` 与 7 个只读工具，但没有完整的会话管理、SSE/Streamable 分块、协议版本协商细分；鉴权沿用浏览器会话，生产需增加应用密钥 + 委托用户与能力范围校验。
7. **前端未接线**：按文档现状保留本机 Demo；本后端已开启 `5173/4173` CORS，接入时按 §1.2 的幂等键、`X-Assignment-Id`、`If-Match` 改造请求层。
8. **未覆盖的预留能力**：前端应用管理页、CLI/Webhook、月度封账、多人贡献分配等属 P1/P2，不在本轮。
9. **指标细节**：当前为试点口径；组织时区、近 N 天是否含当天、迟到窗口、低样本阈值、积分版本已集中到配置/常量，待业务签字后固化。

### 8.1 生产部署（Windows 原生）

```powershell
cd F:\EasyHub\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 1) 初始化原生 MySQL、写入 env、执行 Alembic
.\deploy\bootstrap-mysql.ps1 -DbHost 47.100.94.128 -RootPassword "<root密码>" -AppPassword "<应用密码>" -EnvFile .\deploy\easyhub.env

# 2) 前台验证（env 里配置 EASYHUB_REDIS_URL）
.\deploy\run-api.ps1 -EnvFile .\deploy\easyhub.env -Foreground
.\deploy\check-health.ps1

# 3) 管理员登记开机任务（SYSTEM，失败自动重启）
powershell -ExecutionPolicy Bypass -File .\deploy\install-api-task.ps1 -EnvFile .\deploy\easyhub.env
```

- 使用公司 MySQL 8 + Redis；API 以 4 个 uvicorn worker 监听 `127.0.0.1:8000`，由 IIS/Nginx 终止 TLS 并反向代理。
- 生产环境变量会触发 `Settings.validate()`：必须关闭 dev 登录、强制 secure cookie、关闭自动建表/自动播种、禁止 wildcard CORS、禁止 SQLite（除非显式允许只读试点）。
- 备份用 `deploy\backup-mysql.ps1` 注册每日任务；恢复、升级、故障排查见 [deploy/README.md](./deploy/README.md)。
- 文件存储当前为本地磁盘，生产建议替换为对象存储；反向代理需透传 `X-Request-Id`、限制请求体、终止 TLS。


---

## 9. 联调示例

```powershell
# 1. 登录
curl -c cookies.txt -X POST http://127.0.0.1:8000/api/v1/auth/dev-login ^
  -H "Content-Type: application/json" -d "{\"person_id\":\"p_zhou\"}"

# 2. 集市检索（按个人主属受众过滤）
curl -b cookies.txt "http://127.0.0.1:8000/api/v1/tools?q=%E8%A1%A8%E6%A0%BC&include_facets=true"

# 3. 详情与 ETag
curl -b cookies.txt -D - http://127.0.0.1:8000/api/v1/tools/t_sheet

# 4. 申请下载并取文件
curl -b cookies.txt -X POST http://127.0.0.1:8000/api/v1/tools/t_sheet/downloads ^
  -H "Content-Type: application/json" -H "Idempotency-Key: %RANDOM%" ^
  -d "{\"version_id\":\"v_12\"}"

# 5. 部门驾驶舱（必须带任职）
curl -b cookies.txt "http://127.0.0.1:8000/api/v1/dashboards/department?direction=consumer" ^
  -H "X-Assignment-Id: a_zhou_ops"
```

Windows PowerShell 下 `%RANDOM%` 是 cmd 语法；PowerShell 可用 `[guid]::NewGuid().ToString()`。更完整的调用顺序见 `scripts/smoke_flow.py`。



