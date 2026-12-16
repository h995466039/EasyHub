# Easy Hub 账号、密码与角色说明

> 适用环境：本地开发 / 测试部署（预置演示账号）。不开放自助注册，账号由管理员统一开通。
> 生产环境必须接入公司 SSO，并停用或轮换以下预置账号。

## 1. 登录方式

- 页面登录：访问 Easy Hub 登录页，输入「账号 + 密码」。
- 接口登录：

```http
POST /api/v1/auth/login
Content-Type: application/json

{"username": "shenjianing", "password": "EasyHub@123"}
```

- 登录成功后由服务端写入 `HttpOnly` 会话 Cookie `easyhub_session`。
- 密码使用 PBKDF2-HMAC-SHA256 + 随机盐哈希存储在 `persons.password_hash`，数据库中不保存明文。
- 预置账号统一初始密码：**`EasyHub@123`**（21 个账号相同，仅用于试点/演示）。

## 2. 部门树

```text
数据通信维护部（根部门，dep_root，code=ROOT）
├─ 路由器维护部（dep_dev，code=ROUTER）
├─ 维护系统部（dep_ops，code=SYS）
└─ DCN园区维护部（dep_fin，code=DCN）
```

- 每名员工有且仅有一个有效主属部门。
- 每个部门设一名部长；角色显示名统一为 **部长**，权限按部门层级和任职范围（`ROOT` / `DEPARTMENT`）区分。
- 其他部门由根部门部长在「系统管理 → 部门树」中继续新增（`POST /api/v1/departments`）；子部门部长也可以在本部门下新增下级部门。
- **可见性自上而下**：根部门（数据通信维护部）部长可以看到整棵部门树下的全部已上架工具；上级部门可以看到下级部门受众范围内的工具；同级部门之间仍按工具受众隔离。
- 所有员工默认拥有个人驾驶舱；只要发布或维护过工具（无需额外角色），系统会自动为其开放「个人运营驾驶舱」。

## 3. 预置账号清单

统一初始密码：**`EasyHub@123`**

| 账号 | 姓名 | 角色 | 所属部门 | 任职范围 / 说明 |
|---|---|---|---|---|
| `shenjianing` | 沈佳宁 | 部长 | 数据通信维护部（根部门） | 根部门部长，ROOT 范围：部门树/成员/角色/审计/全部门审核 |
| `liangchen` | 梁晨 | 部长 | 路由器维护部 | 子部门部长，DEPARTMENT 范围：部门统计、组织目录 |
| `zhouhe` | 周禾 | 部长 | 维护系统部 | 子部门部长，DEPARTMENT 范围：部门统计、组织目录 |
| `wangbowen` | 王博文 | 部长 | DCN园区维护部 | 子部门部长，DEPARTMENT 范围：部门统计、组织目录 |
| `chenzihang` | 陈子航 | 审核员 | 路由器维护部 | `release.review`：路由器维护部审核 |
| `xuxinran` | 许欣然 | 审核员 | 维护系统部 | `release.review`：数据通信维护部（全部门）审核 |
| `linlan` | 林岚 | 员工 + 创作者 | 路由器维护部 | 基础员工权限 + `tool.stats.own`；`t_sheet`、`t_report`、`t_code` 作者 |
| `hechuan` | 何川 | 应用负责人 | 路由器维护部 | `app.metrics`；应用 `app_1` 负责人 |
| `zhaomin` | 赵敏 | 平台运营 | 数据通信维护部（根部门） | `ops.platform`、`audit.read`、组织级统计 |
| `sunyue` | 孙悦 | 员工 | 维护系统部 | 基础员工权限；`t_excel`、`t_pdf` 作者 |
| `qiyuan` | 齐远 | 员工 | 路由器维护部 | 基础员工权限；`t_json`、`t_log` 作者 |
| `zhangwei` | 张伟 | 员工 | 路由器维护部 | 基础员工权限 |
| `lina` | 李娜 | 员工 | 路由器维护部 | 基础员工权限 |
| `wangqiang` | 王强 | 员工 | 路由器维护部 | 基础员工权限 |
| `xintongshi` | 新同事 | 员工 | 路由器维护部 | 基础员工权限 |
| `liuyang` | 刘洋 | 员工 | 维护系统部 | 基础员工权限 |
| `chenjing` | 陈静 | 员工 | 维护系统部 | 基础员工权限 |
| `yangfan` | 杨帆 | 员工 | 维护系统部 | 基础员工权限 |
| `wulei` | 吴磊 | 员工 | DCN园区维护部 | 基础员工权限 |
| `zhouting` | 周婷 | 员工 | DCN园区维护部 | 基础员工权限 |
| `xutao` | 徐涛 | 员工 | DCN园区维护部 | 基础员工权限 |

> 另有测试专用夹具：`p_new` 对应账号 `xintongshi` 已挂在路由器维护部；后端测试中的“待分配员工”由测试动态创建，不占用预置账号。

## 4. 角色与权限说明

| 显示角色 | 内部角色 code | 权限键 | 工作台模板 | 说明 |
|---|---|---|---|---|
| 员工 | `STAFF` | `self.read`、`tools.read`、`tools.create`、`tools.download`、`reviews.write`、`favorites.write` | `personal` | 所有在职员工默认 |
| 创作者 | `CREATOR` | 员工权限 + `tool.stats.own` | `personal`、`creator` | 有作品统计视角 |
| 部长 | `LEAD` | 完整的部门管理权限包：员工权限 + `tool.stats.own`、`tools.archive`、`tools.suspend`、`tools.transfer`、`release.review`、`ops.department`、`directory.read`、`departments.read`、`departments.manage`、`memberships.manage`、`assignment.manage`、`role.create`、`role.rename`、`role.policy.manage`、`role.disable`、`domains.manage`、`audit.read`、`stats.department`、`stats.organization`、`stats.person`、`stats.compare`、`app.manage`、`rankings.read`、`statistics.read` | `personal`、`department`、`operations` | 子部门部长（DEPARTMENT 范围，含下级部门）；驾驶舱可见部门/运营/个人 |
| 部长 | `ADMIN` | 与 `LEAD` 相同的完整部门管理权限包 | `personal`、`organization`、`operations` | 根部门部长（ROOT 范围，覆盖整个部门树）；驾驶舱可见组织/运营/个人 |
| 审核员 | `REVIEWER` | 员工权限 + `release.review`、`ops.department`、`rankings.read`、`statistics.read`、`directory.read` | `personal`、`operations` | 按任职范围审核发布 |
| 平台运营 | `PLATFORM` | 员工权限 + `ops.platform`、`audit.read`、`stats.organization`、`rankings.read`、`statistics.read` | `personal`、`platform` | 平台运营工作台 |
| 应用负责人 | `APP_OWNER` | 员工权限 + `app.metrics` | `personal`、`application` | 查看应用工作台指标 |

**部门树权限层级（从上到下、从大到小）：**

- 根部门（数据通信维护部）部长为 `ROOT` 任职，覆盖整棵部门树，可使用组织驾驶舱、运营驾驶舱，并管理全局角色/业务领域/任职分配。
- 子部门（路由器维护部 / 维护系统部 / DCN园区维护部）部长为 `DEPARTMENT` 任职（`include_descendants=true`），覆盖本部门及所有下级部门：拥有发布审核、工具归档/下架/移交、成员与下级部门管理、统计与运营驾驶舱等本层级全部权限。
- 全局配置权限（`role.*`、`domains.manage`、`assignment.manage`）只对 `ROOT` 任职开放；子部门部长调用会得到 `403 OUT_OF_SCOPE`。
- 所有角色（包括普通员工）都有个人驾驶舱视角；发布或维护过工具的员工会自动获得个人运营驾驶舱；子部门部长有部门驾驶舱 + 运营驾驶舱；根部门部长有组织驾驶舱 + 运营驾驶舱。
- 两个内部角色 `LEAD` / `ADMIN` 的显示名均为「部长」，权限集合完全一致，差异仅由部门层级和任职范围（`scope_kind`/`scope_id`/`include_descendants`）决定。

## 5. 说明

- 所有示例人员、账号、密码与组织数据均为试点夹具，不代表真实人事信息。
- 修改密码或接入公司 SSO 后，应删除/停用上述演示账号。
- 更完整的后端夹具说明见 [`backend/README.md`](./backend/README.md) §2，前端开发说明见 [`FRONTEND_DEVELOPMENT.md`](./FRONTEND_DEVELOPMENT.md)。
