# Easy Hub 后续路线图

基线：78 条路径 / 90 个 Swagger 操作；65 个 pytest；32 个 Playwright 用例、170 次真实点击（原有 76 个操作全覆盖，新增 14 个开放平台操作由 pytest 覆盖）。当前实现是**本地试点 + MySQL/Redis 生产基线**，前端已开始 API 模式接线。

## 本轮已完成（并发与生产基线）

- [x] 修复排行口径（current 分母、应用方向只算消费方、低样本并集）、领域计数、下载任职绑定、审计范围、部门名动态。
- [x] 积分因果唯一 + 原子重开/冲销、关键写路径行锁、幂等 PENDING/DONE 占位、请求体上限、按用户/IP 限流。
- [x] 驾驶舱/统计/排行/集市/详情改为 SQL 聚合或短 TTL 缓存；补复合索引；消除驾驶舱明细与评论作者 N+1。
- [x] MySQL 连接池/方言、Redis 共享缓存、SQLite WAL（只设一次）、`/ready`、请求日志开关、生产配置守卫。
- [x] `ApplicationGrant`、应用密钥轮换/暂停、授权/撤销、应用侧工具/版本/下载、`AppRequestLog` 与应用工作台请求指标。
- [x] Alembic 初始迁移、Windows 原生部署脚本（任务计划、PG 初始化、备份、Nginx/IIS）、`seed_scale.py`、`load_test.py`。
- [x] 65 个 pytest、32/32 Playwright 回归；200 并发在真实 MySQL 8 + Redis 上跑通（2484 请求、113 RPS、100% 成功、P95 3.64 s）。
- [x] 已部署测试环境：Debian 12 + MySQL 8.0.46 + Redis 7 + systemd + Nginx `/easyhub/` 子路径（页面登录，待接公司 SSO）。

**未完成（下一阶段）**：前端完整页面接线、Outbox/后台消费者、对象存储/文件扫描、Redis 限流、应用配额/异常队列、MySQL 生产配置调优。


结论：功能闭环已经成立，但离“可试点上线”还差四类硬工作——**正确性快修、前端接线、开放平台、生产安全与运维**。新特性应排在它们之后。

---

## 0. 当前做得好的部分

- 组织、任职、角色、范围与受众的访问模型完整；管理动作强制单条任职。
- 发布 → 预览 → 提交 → 独立审核 → 下载 → 评价 → 归档/移交的闭环可跑通。
- 评分账本、事件去重、低样本隐藏、ETag/幂等键/统一错误体都有实现和测试。
- OpenAPI 3.1 可直接生成前端类型；Swagger UI 已覆盖全部 76 个操作。

---

## 1. P0：先修正确性（约 1-2 人日）

这些是**代码级已确认的问题**，不是“以后优化”。

| # | 问题 | 位置 | 影响 | 建议修法 |
|---|---|---|---|---|
| 1 | 部门榜 `period_mode=current` 时 `employees=1`，`per_capita` 变成“贡献总分”，`coverage` 变成“用户数” | `app/routers/rankings.py:339-356` | 当前模式的部门人均/覆盖率口径错误 | 当前模式用当前在职人数；或强制 `per_capita/coverage` 只允许 `period` |
| 2 | 部门榜的 `users` 同时并集了提供方和消费方事实 | `app/routers/rankings.py:333-338` | 部门应用榜人数虚高 | 应用榜只按 `consumer_dept_id`；贡献榜单独按提供方 |
| 3 | 部门榜 `sample = 贡献人数 or 使用人数` | `app/routers/rankings.py:344` | 有贡献人时忽略大量使用者，错误触发低样本隐藏 | 用“贡献人 ∪ 使用者”的去重人数 |
| 4 | `GET /domains` 未传 `include_counts` 也返回 `visible_count: 0` | `app/routers/domains.py:93` | 前端会显示错误计数 | 只有 `include_counts=true` 时才传计数 |
| 5 | 下载引用没有绑定申请时的任职/角色；内容端只重判受众 | `app/routers/downloads.py:54-60, 96-100` | 任职被撤销但主属受众仍在时，旧引用仍可下载，违反“同一身份、任职和版本重新校验” | 保存 `assignment_id`；内容端重新校验该任职仍有效且含 `tools.download` |
| 6 | `GET /audits` 只校验 `audit.read`，不按任职范围过滤 | `app/routers/audits.py:41-54` | 有审计权的分支管理员能看到全组织审计，可能越权 | 按 `assignment` 的 scope 过滤；平台运营单独授权 |
| 7 | 部门改名后 `assignment.scope_label` 仍是旧文本 | `app/models.py` 的 `scope_label` + `app/routers/org.py` 改名路径 | 视角、审批、任职列表显示过期部门名 | 不再持久化展示文本，一律从当前部门树生成；或改名时批量更新 |
| 8 | 积分去重是应用层 `open_entry` 再插入，没有数据库唯一约束 | `app/services/score.py:130` | 两个并发收藏/评价可能重复入账 | 增加 `score_cause` 唯一键或可撤销代际字段；并发冲突重试 |
| 9 | 审批/工具/版本等更新是“先读 revision 再写”，没有条件 UPDATE | `app/services/preconditions.py` + 各路由 | 真正并发时可能丢失更新（SQLite 只是碰巧串行） | `UPDATE ... WHERE id=? AND revision=?` 并检查 rowcount；或 MySQL 行锁 |
| 10 | 工具集市/详情/评论存在 N+1 | `app/serializers.py:93-130`、`tool_cards`、`review_payload` | 100 条列表可能产生数百次查询 | 批量预取部门树、角色权限、作者、审批；`_actions_for` 批量化 |

**验收**：补 5 条回归测试——部门榜 current 模式、部门应用榜只算消费方、低样本并集、未授权审计范围、下载引用绑定任职；并发收藏/审批用线程各跑 20 次只产生一次入账/一个终态。

---

## 2. P0：前端接线（约 1-3 周）

这是产品可用性的最大缺口。`src/` 目前没有任何 `fetch`/`axios`；`store.ts` 仍用 `localStorage` 存业务数据。后端再完整，员工也还看不到。

### 2.1 最小可用接线

1. **API 客户端**：`src/api/client.ts`
   - `credentials: include`、统一 `X-Request-Id`。
   - 每个用户操作生成 `Idempotency-Key`；网络重试复用原值。
   - 管理/驾驶舱请求从当前视角注入 `X-Assignment-Id`。
   - 更新/删除自动带 `If-Match`；处理 412/428 后重新拉详情。
   - 把错误体 `code/message/fields/request_id` 映射到表单与 toast。
2. **类型生成**：用 `openapi-typescript` 从 `backend/openapi.json` 生成 `src/api/schema.d.ts`，CI 检查与后端无 drift。
3. **登录与视角**：启动时 `GET /me` → 未分配停在待分配页；`GET /me/views` 渲染视角；只持久化 `assignment_id + template_key`。
4. **请求取消**：切换视角时 abort 旧请求并丢弃迟到响应（文档明确要求）。
5. **页面顺序**：任务集市/详情 → 发布向导 → 审核中心 → 个人空间 → 七类驾驶舱 → 系统管理。
6. **停用本地业务数据**：`hub`、`team`、`entries`、`drafts` 不再写 `localStorage`；只保留主题、布局、上次视角等非敏感偏好。

### 2.2 验收

- 断网、401、403、404、409、412、429、503 都有明确 UI 行为，不吞错。
- 两个部门视角快速切换，旧响应不覆盖新视角。
- 发布向导完整走通一次真实后端：草稿 → 附件 → 预览 → 提交 → 独立审核 → 上架。
- Playwright 改为点击真实 Vue 页面（不再只点 Swagger），至少覆盖 6 条主路径。

### 2.3 建议引入

`openapi-typescript`、`@tanstack/vue-query`（缓存/失效/重试）、`pinia`（会话与视角）、`vitest` + `msw`（前端单测）、Playwright（真实页面 E2E）。

---

## 3. P0：开放平台与授权（约 1-2 周）

`spec.md` §8.2/§8.3 的 P0.3 尚未闭环：目前只有 `Application` 表和 `POST /usage-events` 的 app key，没有应用管理、授权和代用户下载。

### 3.1 需要补的模型与接口

- `ApplicationGrant`：`app_id, scopes, audience, valid_to, status, revision`。
- `POST /applications`、`GET /applications`、`POST /applications/{id}/grants`、`POST /grants/{id}/revoke`。
- `POST /applications/{id}/rotate-key`，旧 key 宽限期与撤销。
- 应用身份下载：`POST /tools/{id}/downloads` 支持应用主体 + 委托用户；内容端重验应用、scope、委托上下文、版本受众。
- 应用请求日志：`AppRequestLog`（路由、状态、耗时、成功/失败、app_id、时间），才能把 `app_requests/success_rate/p95_ms` 从 `not_connected` 变成真实值。
- 用量事件异常队列：目前迟到/冲突只标 `pending_review`，没有查询与处置入口；需要 `GET /usage-exceptions`、`POST /usage-exceptions/{id}/resolve`。

### 3.2 验收

- 应用只能看到被授权的工具/版本；撤回授权后下一个请求即失效。
- 应用不能代替用户扩大范围；纯应用调用不计员工人数。
- 同一事件重试/跨系统转发只留一条事实和一份积分。
- 应用工作台的请求量、成功率、P95 来自真实日志。

---

## 4. P0：生产安全与运维基线（约 1 周）

| 项 | 当前 | 建议 |
|---|---|---|
| 身份 | 本地 `dev-login` / `X-Dev-Person` | 接企业 SSO 网关；生产启动时强制 `EASYHUB_DEV_MODE=false`，否则拒绝启动 |
| Cookie | `secure=false` 默认 | 生产强制 secure、SameSite、CSRF token |
| 限流 | 无 | 登录、搜索、下载、写操作分别按用户/IP 限流；429 + `Retry-After` |
| 请求体 | JSON 无上限 | 增加 `Content-Length` 上限与超时；上传分块落地 |
| 文件检查 | 扩展名/大小/SHA-256 同步 PASSED | 接 ClamAV/沙箱扫描；隔离桶；超时重试；失败替换 |
| 存储 | 本地磁盘 | S3/MinIO 私有桶；签名 URL；服务端流式校验 |
| 审计 | 全组织可见 | 按任职 scope；保留期、导出、脱敏 |
| 密钥 | Demo app key 写在种子 | Secret Manager；轮换；不在日志/响应中出现 |
| 会话/幂等/预览 | 无清理任务 | 定时清理过期会话、幂等记录、预览、下载引用 |
| 部署 | 无部署脚本/CI/迁移 | Windows 原生脚本 + Alembic、GitHub Actions/流水线、备份恢复演练 |

**验收**：一份上线检查表——关闭 dev 后 Start 失败、跨站写请求被拒、100 MB 请求被拒、恶意文件不进分发、审计按范围可见、备份可恢复。

---

## 5. P1：性能与架构优化（约 2-4 周）

当前代码是“正确优先”的 Python 侧过滤，数据量到 1 万工具 / 100 万事件会明显吃力。

1. **数据库**：MySQL 8 + Alembic；SQLite 仅保留本地开发。移除 `create_all` 作为生产迁移手段。
2. **查询下推**：`GET /tools` 的 q/kind/domain/owner/rating 过滤和排序下推到 SQL；游标改 keyset，避免深页 offset。
3. **指标预聚合**：`UsageFact` → 日/部门/工具投影表；驾驶舱与排行不再 `facts_between` 全量加载。1M 事件下目标 P95：搜索/详情 ≤ 800 ms、汇总 ≤ 2 s（spec §10）。
4. **批量序列化**：一次请求预取部门树、角色权限、作者、审批；消除 `_actions_for` 与评论作者 N+1。
5. **索引**：补 `(org_id, provider_dept_id, occurred_at)`、`(org_id, consumer_dept_id, occurred_at)`、`(org_id, type, occurred_at)`；`ScoreEntry` 增加唯一/代际约束。
6. **文件**：上传流式写盘、下载缓存 SHA-256（或启动时校验一次）、支持 Range。
7. **缓存**：角色目录、领域目录、部门树、`/me/views` 短 TTL 缓存；写操作精确失效。
8. **HTTP**：gzip/brotli、ETag + `If-None-Match` 304、请求超时、连接池。
9. **Outbox/后台任务**：通知、统计投影、搜索索引从请求事务解耦；可重试、幂等。
10. **负载测试**：k6/Locust 固定夹具，50 并发读取、下载、审批；记录 P95 与错误率。

---

## 6. P1：数据模型补齐

| 缺失 | 影响 | 建议 |
|---|---|---|
| `DepartmentHistory` | 改名/移动后只有审计，无法按历史路径还原报表 | 分段有效期表，事件时间匹配 |
| `RolePermission` / `RoleView` 规范化 | 权限 JSON 便于实现，但难做差异预览/审计/查询 | 拆表 + 角色策略版本 |
| `AudiencePolicy` / 独立受众修订 | 目前“仅改可见范围”必须发新版本；spec 要求单独策略修订与审批 | 增加策略修订与审批对象；版本受众快照保留 |
| `ApplicationGrant` / `Grant` | 开放平台授权缺失 | 见 §3 |
| `UsageException` | 迟到/冲突事件无处置入口 | 见 §3 |
| `Outbox` | 通知/投影失败无重试 | 事务内写 outbox，消费者幂等 |
| `MonthlySnapshot` | 月榜冻结、历史报表 | P1 快照表 |
| `AppRequestLog` | 应用指标无法计算 | 见 §3 |
| `ScoreCause` 唯一键 | 并发重复计分 | 见 §1-8 |

---

## 7. P1/P2：值得引入的产品特性

### 7.1 运营治理（P1，优先）

- 审批任务分派/转交/超时提醒/代理到期；`UNASSIGNED` 的运营待办。
- 事件异常队列与人工复核（误报冲销、重复事实、迟到修正）。
- 月度榜单冻结、规则版本切换、报表导出（CSV/Excel）。
- 订阅报表、Webhook、组织批量同步、CLI。
- 审计检索与导出；数据保留策略。

### 7.2 协作与发现（P1/P2）

- 多贡献人按比例分配积分（P1）。
- 需求广场、认领、Issue、评论举报/治理（P1）。
- 全文检索（MySQL FULLTEXT 或 Meilisearch）；当前是多词 `in` 子串。
- 语义检索、智能问数、能力地图、推荐（P2，先有足够数据再做）。
- 站内实时通知（SSE）与邮件摘要。

### 7.3 MCP（P1）

- 完整 Streamable HTTP 会话/SSE、协议版本协商。
- 应用身份 + 委托用户鉴权；`tools/list` 按当前主体过滤。
- 调用限流、审计、结构化业务错误；禁止把附件/登录信息嵌入上下文。

### 7.4 驾驶舱（P1）

- 组织总览的跨部门流向、维护缺口、嵌套部门滚动。
- 运营工作台的逾期 aging、交接队列、缺岗。
- 平台工作台的真实队列延迟、统计延迟、分发异常。
- 应用工作台的真实请求/成功率/P95（依赖 §3）。

---

## 8. 测试与质量补强

| 缺口 | 建议 |
|---|---|
| 无真实并发测试 | 线程/async 并发审批、收藏、评价、同幂等键请求，断言只产生一个终态/一次入账 |
| 无安全测试 | IDOR、伪造 `X-Assignment-Id`、路径穿越、恶意文件名、URL 账号口令、限流、会话撤销 |
| 无负载测试 | k6/Locust：1 万工具/100 万事实夹具，50 并发，记录 P95 |
| 无前端 E2E | 前端接线后用 Playwright 点真实 Vue 页面；覆盖 320/390/1024/1440 |
| 无跨浏览器 | Chromium + Firefox/WebKit 至少跑核心流程 |
| 无契约测试 | OpenAPI snapshot、`openapi-typescript` 生成后 `tsc` 检查；破坏性变更进版本控制 |
| 无覆盖率门槛 | `pytest --cov`，核心 access/score/metrics 覆盖率目标 ≥ 85% |
| 无无障碍 | Playwright + axe，键盘可达视角切换/筛选/发布/改名 |
| E2E 依赖 Swagger DOM | Swagger 升级会破；前端接线后以真实页面 E2E 为主，Swagger 只做 API 冒烟 |

---

## 9. 推荐顺序（单人/小团队）

| 阶段 | 内容 | 粗估 |
|---|---|---|
| Sprint 1 | §1 的 10 个正确性快修 + 回归/并发测试；补 `/ready`、请求体上限、生产 dev 模式守卫 | 3-5 天 |
| Sprint 2 | 前端 API 客户端/类型生成/登录/视角/集市/详情 | 1-2 周 |
| Sprint 3 | 发布向导/审核/个人空间/驾驶舱接线；真实 Vue E2E | 1-2 周 |
| Sprint 4 | 开放平台 ApplicationGrant/应用下载/请求日志/异常队列 | 1-2 周 |
| Sprint 5 | MySQL/Alembic/Outbox/投影/CI/Windows 部署/监控 | 2-3 周 |
| Sprint 6 | 运营治理与 P1 产品特性（按业务优先级） | 持续 |

---

## 10. 现在不建议做

- 微服务拆分、Kubernetes：单模块 + 清晰边界足够，先解决前端和正确性。
- 语义搜索/推荐/NL 问数：没有足够使用数据和口径确认，先做全文检索与报表。
- 多租户：当前是单公司内部部署，组织根已隔离，不要提前引入租户维度。
- 自研对象存储/消息队列：用成熟组件。
- 在 Swagger E2E 上继续堆用例：前端接线后应转向真实 Vue 页面。

---

## 11. 需要业务确认的决策

1. 低样本阈值是否 5？跨部门对标隐藏到什么粒度？
2. 积分 `v1` 的分值/去重/冲销规则是否签字？
3. “仅改可见范围”是否允许独立策略修订？审批人规则？
4. 应用身份与委托用户的边界；第三方应用是否能下载文件。
5. 组织数据源、时区、近 N 天是否含当天、迟到窗口 7 天。
6. 审计保留期、可见范围、导出权限。
7. SSO 网关、文件检查服务、对象存储与密钥管理的选型。

---

## 12. 建议的下一步

如果只能做一件事：**先做 §1 的 10 个正确性快修并补并发回归**。它们不改产品形态，但直接决定后续前端接线和试点数据是否可信。

做完后立刻进入 **前端最小接线**（§2.1 的 1-4 项），否则浏览器验收始终只是 Swagger，不是员工产品。



