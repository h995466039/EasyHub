# Easy Hub 后端 Playwright 浏览器验收报告

生成时间：**2026-12-13T14:04:36+08:00** ｜ 浏览器：**Chrome (Playwright channel) 158.0.8127.109** ｜ 服务：**http://127.0.0.1:8031** ｜ 视口：**1440 x 1100（headless）**

## 结论

- 用例：**32**，通过 **32**，失败 **0**，通过率 **100.0%**
- 真实点击：**170** 次表单执行，覆盖 **76/90** 个 Swagger 操作
- 总耗时：**247.1 s** ｜ 控制台错误 **0** ｜ 预期 4xx 资源提示 **13** ｜ 页面错误 **0** ｜ 请求失败 **0**

> 所有浏览器用例通过；没有发现阻断级缺陷。

## 本轮发现并修复

- `POST /me/notifications/read-all` 在 `through` 为非法字符串时曾返回 500；已改为 422，并补充 `tests/test_edge_cases.py`。
- `GET /audits` 的 `from` 查询参数曾因缺少 alias 被忽略；已修正为 `from` 并补充单测。
- 测试脚本层发现 Swagger 表单会跨执行保留查询参数；已改为每个用例重载页面，避免测试互相污染。

## 环境

| 项 | 值 |
|---|---|
| 服务地址 | http://127.0.0.1:8031 |
| 浏览器 | Chrome (Playwright channel) 158.0.8127.109 |
| Playwright | 1.66.0 |
| 视口 | 1440 x 1100（headless） |
| Python | 3.14.3 |
| 操作系统 | Windows-11-10.0.26300-SP0 |
| 数据库 | SQLite 一次性库（e2e/run.db） |
| 种子数据 | 自动写入验收夹具 |
| 开始时间 | 2026-12-13T14:00:29+08:00 |
| 结束时间 | 2026-12-13T14:04:36+08:00 |
| 耗时 | 247.1 s |
| 服务端版本 | 1.0.0 |
| Swagger 操作数 | 90 |
| 用例定义 | e2e/cases.py |

## 能力覆盖

| 能力 | 用例 | 通过 | 失败 | 操作数 |
|---|---:|---:|---:|---:|
| 认证与会话 | 3 | 3 | 0 | 11 |
| 工具集市与详情 | 4 | 4 | 0 | 15 |
| 收藏与评价 | 3 | 3 | 0 | 14 |
| 我的空间与消息 | 2 | 2 | 0 | 11 |
| 发布与版本 | 2 | 2 | 0 | 10 |
| 审批 | 1 | 1 | 0 | 6 |
| 下载与分发 | 1 | 1 | 0 | 5 |
| 生命周期与移交 | 2 | 2 | 0 | 16 |
| 组织与调岗 | 3 | 3 | 0 | 19 |
| 角色与审计 | 2 | 2 | 0 | 14 |
| 领域管理 | 1 | 1 | 0 | 9 |
| 七类驾驶舱 | 3 | 3 | 0 | 13 |
| 统计排行与元数据 | 1 | 1 | 0 | 7 |
| 用量回传 | 1 | 1 | 0 | 5 |
| MCP 入口 | 1 | 1 | 0 | 4 |
| 边界与负向 | 2 | 2 | 0 | 11 |

## 用例明细

| 编号 | 能力 | 场景 | 预期 | 结果 | 操作数 | 耗时 | 截图 |
|---|---|---|---|---|---:|---:|---|
| AUTH-01 | 认证与会话 | 员工登录、会话与视角 | 登录返回 200，Cookie 生效，返回个人与部门视角 | PASS | 5 | 5.5 s | [查看](screenshots\AUTH-01.png) |
| AUTH-02 | 认证与会话 | 退出登录与未登录拒绝 | 退出 204，未登录访问 /me 返回 401 | PASS | 3 | 3.4 s | [查看](screenshots\AUTH-02.png) |
| AUTH-03 | 认证与会话 | 待分配人员禁止投稿 | /me 显示 UNASSIGNED，建稿返回 403 | PASS | 3 | 3.4 s | [查看](screenshots\AUTH-03.png) |
| CAT-01 | 工具集市与详情 | 集市列表、分面、排序与搜索 | 运营部可见 4 个工具，分面计数正确 | PASS | 4 | 3.8 s | [查看](screenshots\CAT-01.png) |
| CAT-02 | 工具集市与详情 | 工具详情、版本与评价样本 | 详情统计、受众、ETag 与版本一致 | PASS | 4 | 4.7 s | [查看](screenshots\CAT-02.png) |
| CAT-03 | 工具集市与详情 | 财务部隔离与深链 404 | 只看到全组织工具，受限工具无任何元数据泄露 | PASS | 4 | 5.0 s | [查看](screenshots\CAT-03.png) |
| CAT-04 | 工具集市与详情 | 外链型工具访问计数 | 返回 HTTPS 入口并记录访问 | PASS | 3 | 4.5 s | [查看](screenshots\CAT-04.png) |
| INT-01 | 收藏与评价 | 收藏幂等与取消 | 重复收藏不反转，取消降到 1，再收藏恢复 2 | PASS | 5 | 4.6 s | [查看](screenshots\INT-01.png) |
| INT-02 | 收藏与评价 | 评价改星、降星与撤销 | ONE 人一样本，5→4→3→撤销，均分随动 | PASS | 6 | 5.9 s | [查看](screenshots\INT-02.png) |
| INT-03 | 收藏与评价 | 作者自评/自藏禁止 | 两个动作均返回 403 SELF_ACTION_FORBIDDEN | PASS | 3 | 3.7 s | [查看](screenshots\INT-03.png) |
| SPACE-01 | 我的空间与消息 | 我的发布、草稿、收藏、评价与积分 | 六类个人视图均可读且有数据 | PASS | 7 | 9.6 s | [查看](screenshots\SPACE-01.png) |
| SPACE-02 | 我的空间与消息 | 消息列表、单条已读与全部已读 | 未读数递减到 0 | PASS | 4 | 4.7 s | [查看](screenshots\SPACE-02.png) |
| PUB-01 | 发布与版本 | 建稿、上传附件、保存完整草稿 | 201/200，附件 PASSED，版本修订 2 | PASS | 5 | 7.6 s | [查看](screenshots\PUB-01.png) |
| PUB-02 | 发布与版本 | 提交预览、正式提交与新版本草稿 | 预览可提交，提交进入 PENDING，版本可删 | PASS | 5 | 8.3 s | [查看](screenshots\PUB-02.png) |
| APV-01 | 审批 | 审核队列、预览、通过与否决权限 | 独立审核人通过；无审核权负责人 403 | PASS | 6 | 6.7 s | [查看](screenshots\APV-01.png) |
| DWN-01 | 下载与分发 | 下载授权、真实文件下载与摘要校验 | 点击下载文件，SHA-256/大小一致，计数 1 | PASS | 5 | 6.7 s | [查看](screenshots\DWN-01.png) |
| LIF-01 | 生命周期与移交 | 归档并退出集市 | 归档 200，普通读者 404，列表消失 | PASS | 6 | 5.8 s | [查看](screenshots\LIF-01.png) |
| ORG-01 | 组织与调岗 | 部门、成员、任职查询与主属建立 | 目录可读，待分配人员变为财务部在职 | PASS | 7 | 8.9 s | [查看](screenshots\ORG-01.png) |
| ORG-02 | 组织与调岗 | 部门创建、改名、移动、停用 | 路径更新为研发→运营，空节点可停用 | PASS | 6 | 11.1 s | [查看](screenshots\ORG-02.png) |
| ROLE-01 | 角色与审计 | 角色改名影响预览与视角联动 | 改名后原任职范围/动作不变，显示名更新 | PASS | 6 | 7.2 s | [查看](screenshots\ROLE-01.png) |
| ROLE-02 | 角色与审计 | 角色复制/策略/停用、任职授予/收回、审计 | 全部 200/201，审计含改名与授权 | PASS | 8 | 13.5 s | [查看](screenshots\ROLE-02.png) |
| DOM-01 | 领域管理 | 领域创建、改名、排序、迁移停用 | 迁移 0 个工具，目录 ETag 生效 | PASS | 9 | 12.8 s | [查看](screenshots\DOM-01.png) |
| DASH-01 | 七类驾驶舱 | 个人与创作者驾驶舱 | 有效使用 3 次，作品指标与退回待办 | PASS | 3 | 3.1 s | [查看](screenshots\DASH-01.png) |
| DASH-02 | 七类驾驶舱 | 部门、组织与运营驾驶舱 | 内部应用 5 次/覆盖率 0.6667，运营有审批任务 | PASS | 6 | 4.9 s | [查看](screenshots\DASH-02.png) |
| DASH-03 | 七类驾驶舱 | 平台与应用驾驶舱 | 平台指标正常，应用请求未接入 | PASS | 4 | 3.5 s | [查看](screenshots\DASH-03.png) |
| STAT-01 | 统计排行与元数据 | 统计口径、三类排行、积分规则与元数据 | 分子=数值，口碑 4.6，部门低样本隐藏 | PASS | 7 | 8.3 s | [查看](screenshots\STAT-01.png) |
| ORG-03 | 组织与调岗 | 调岗影响预览与执行 | 主属改为研发部，运营部任职保留 | PASS | 6 | 7.2 s | [查看](screenshots\ORG-03.png) |
| LIF-02 | 生命周期与移交 | 资产移交双确认与重新审批 | 双方确认后才审批，归属切到研发部 | PASS | 10 | 8.9 s | [查看](screenshots\LIF-02.png) |
| EVT-01 | 用量回传 | 用量回传去重、冲突与受众 | 201→200 duplicate→409→403 | PASS | 5 | 3.8 s | [查看](screenshots\EVT-01.png) |
| MCP-01 | MCP 入口 | MCP 初始化、工具列表与检索调用 | 协议版本正确，检索返回表格合并助手 | PASS | 4 | 3.4 s | [查看](screenshots\MCP-01.png) |
| IDEM-01 | 边界与负向 | 幂等键重放与同键冲突 | 同键同内容复用，同键异内容 409 | PASS | 4 | 3.4 s | [查看](screenshots\IDEM-01.png) |
| NEG-01 | 边界与负向 | 缺少幂等键、过期 ETag 与紧急下架 | 400/412/200，下架后 404 | PASS | 7 | 7.9 s | [查看](screenshots\NEG-01.png) |

## 逐用例步骤

### AUTH-01 员工登录、会话与视角 — PASS

- 能力：认证与会话
- 预期：登录返回 200，Cookie 生效，返回个人与部门视角
- 耗时：5.5 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 健康检查 | GET | `/api/v1/health` | 200 | 200 | PASS | 985 ms |
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1059 ms |
| 读取当前会话 | GET | `/api/v1/auth/session` | 200 | 200 | PASS | 1013 ms |
| 读取当前员工 | GET | `/api/v1/me` | 200 | 200 | PASS | 1096 ms |
| 读取可用视角 | GET | `/api/v1/me/views` | 200 | 200 | PASS | 1042 ms |

![AUTH-01 截图](screenshots\AUTH-01.png)

### AUTH-02 退出登录与未登录拒绝 — PASS

- 能力：认证与会话
- 预期：退出 204，未登录访问 /me 返回 401
- 耗时：3.4 s；操作 3 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1001 ms |
| 退出登录 | POST | `/api/v1/auth/logout` | 204 | 204 | PASS | 1044 ms |
| 未登录访问 /me | GET | `/api/v1/me` | 401 | 401 | PASS | 1046 ms |

![AUTH-02 截图](screenshots\AUTH-02.png)

### AUTH-03 待分配人员禁止投稿 — PASS

- 能力：认证与会话
- 预期：/me 显示 UNASSIGNED，建稿返回 403
- 耗时：3.4 s；操作 3 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_new | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1016 ms |
| 待分配人员查看自己 | GET | `/api/v1/me` | 200 | 200 | PASS | 999 ms |
| 待分配人员尝试建稿 | POST | `/api/v1/tools` | 403 | 403 | PASS | 1113 ms |

![AUTH-03 截图](screenshots\AUTH-03.png)

### CAT-01 集市列表、分面、排序与搜索 — PASS

- 能力：工具集市与详情
- 预期：运营部可见 4 个工具，分面计数正确
- 耗时：3.8 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1018 ms |
| 集市列表带分面 | GET | `/api/v1/tools` | 200 | 200 | PASS | 1272 ms |
| 按下载排序 | GET | `/api/v1/tools` | 200 | 200 | PASS | 671 ms |
| 搜索“表格” | GET | `/api/v1/tools` | 200 | 200 | PASS | 612 ms |

![CAT-01 截图](screenshots\CAT-01.png)

### CAT-02 工具详情、版本与评价样本 — PASS

- 能力：工具集市与详情
- 预期：详情统计、受众、ETag 与版本一致
- 耗时：4.7 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1052 ms |
| 工具详情 | GET | `/api/v1/tools/t_sheet` | 200 | 200 | PASS | 1047 ms |
| 已批准版本列表 | GET | `/api/v1/tools/t_sheet/versions` | 200 | 200 | PASS | 1139 ms |
| 评价列表 | GET | `/api/v1/tools/t_sheet/reviews` | 200 | 200 | PASS | 1174 ms |

![CAT-02 截图](screenshots\CAT-02.png)

### CAT-03 财务部隔离与深链 404 — PASS

- 能力：工具集市与详情
- 预期：只看到全组织工具，受限工具无任何元数据泄露
- 耗时：5.0 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_wang | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1068 ms |
| 财务部查看集市 | GET | `/api/v1/tools` | 200 | 200 | PASS | 1126 ms |
| 财务部访问受限工具深链 | GET | `/api/v1/tools/t_sheet` | 404 | 404 | PASS | 1947 ms |
| 财务部搜索受限工具 | GET | `/api/v1/tools` | 200 | 200 | PASS | 611 ms |

![CAT-03 截图](screenshots\CAT-03.png)

### CAT-04 外链型工具访问计数 — PASS

- 能力：工具集市与详情
- 预期：返回 HTTPS 入口并记录访问
- 耗时：4.5 s；操作 3 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1087 ms |
| 打开外链型工具 | POST | `/api/v1/tools/t_figma/link-opens` | 200 | 200 | PASS | 1193 ms |
| 核对外链访问计数 | GET | `/api/v1/tools/t_figma` | 200 | 200 | PASS | 1913 ms |

![CAT-04 截图](screenshots\CAT-04.png)

### INT-01 收藏幂等与取消 — PASS

- 能力：收藏与评价
- 预期：重复收藏不反转，取消降到 1，再收藏恢复 2
- 耗时：4.6 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1090 ms |
| 收藏工具 | PUT | `/api/v1/tools/t_sheet/favorite` | 200 | 200 | PASS | 1078 ms |
| 重复收藏 | PUT | `/api/v1/tools/t_sheet/favorite` | 200 | 200 | PASS | 510 ms |
| 取消收藏 | DELETE | `/api/v1/tools/t_sheet/favorite` | 200 | 200 | PASS | 1151 ms |
| 恢复收藏 | PUT | `/api/v1/tools/t_sheet/favorite` | 200 | 200 | PASS | 548 ms |

![INT-01 截图](screenshots\INT-01.png)

### INT-02 评价改星、降星与撤销 — PASS

- 能力：收藏与评价
- 预期：ONE 人一样本，5→4→3→撤销，均分随动
- 耗时：5.9 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1035 ms |
| 读取我的评价 | GET | `/api/v1/tools/t_sheet/reviews` | 200 | 200 | PASS | 1108 ms |
| 评价改为 4 星 | PUT | `/api/v1/tools/t_sheet/reviews/me` | 200 | 200 | PASS | 1253 ms |
| 评价降为 3 星 | PUT | `/api/v1/tools/t_sheet/reviews/me` | 200 | 200 | PASS | 607 ms |
| 核对降星后的均分 | GET | `/api/v1/tools/t_sheet/reviews` | 200 | 200 | PASS | 534 ms |
| 撤销评价 | DELETE | `/api/v1/tools/t_sheet/reviews/me` | 200 | 200 | PASS | 1056 ms |

![INT-02 截图](screenshots\INT-02.png)

### INT-03 作者自评/自藏禁止 — PASS

- 能力：收藏与评价
- 预期：两个动作均返回 403 SELF_ACTION_FORBIDDEN
- 耗时：3.7 s；操作 3 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1078 ms |
| 作者收藏自己的工具 | PUT | `/api/v1/tools/t_sheet/favorite` | 403 | 403 | PASS | 1129 ms |
| 作者评价自己的工具 | PUT | `/api/v1/tools/t_sheet/reviews/me` | 403 | 403 | PASS | 1201 ms |

![INT-03 截图](screenshots\INT-03.png)

### SPACE-01 我的发布、草稿、收藏、评价与积分 — PASS

- 能力：我的空间与消息
- 预期：六类个人视图均可读且有数据
- 耗时：9.6 s；操作 7 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1126 ms |
| 我的发布 | GET | `/api/v1/me/tools` | 200 | 200 | PASS | 1122 ms |
| 草稿箱 | GET | `/api/v1/me/drafts` | 200 | 200 | PASS | 1927 ms |
| 我的收藏 | GET | `/api/v1/me/favorites` | 200 | 200 | PASS | 1120 ms |
| 我的评价 | GET | `/api/v1/me/reviews` | 200 | 200 | PASS | 1334 ms |
| 最近使用 | GET | `/api/v1/me/recent-tools` | 200 | 200 | PASS | 1324 ms |
| 我的积分账本 | GET | `/api/v1/me/contributions` | 200 | 200 | PASS | 1364 ms |

![SPACE-01 截图](screenshots\SPACE-01.png)

### SPACE-02 消息列表、单条已读与全部已读 — PASS

- 能力：我的空间与消息
- 预期：未读数递减到 0
- 耗时：4.7 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1090 ms |
| 消息列表 | GET | `/api/v1/me/notifications` | 200 | 200 | PASS | 1108 ms |
| 单条标记已读 | PUT | `/api/v1/me/notifications/n_seed_t_sheet_p_zhou/read` | 200 | 200 | PASS | 1062 ms |
| 全部标记已读 | POST | `/api/v1/me/notifications/read-all` | 200 | 200 | PASS | 1173 ms |

![SPACE-02 截图](screenshots\SPACE-02.png)

### PUB-01 建稿、上传附件、保存完整草稿 — PASS

- 能力：发布与版本
- 预期：201/200，附件 PASSED，版本修订 2
- 耗时：7.6 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1124 ms |
| 创建工具草稿 | POST | `/api/v1/tools` | 201 | 201 | PASS | 1155 ms |
| 上传附件 | POST | `/api/v1/artifacts` | 201 | 201 | PASS | 2061 ms |
| 查询附件检查结果 | GET | `/api/v1/artifacts/art_257dab9988a1` | 200 | 200 | PASS | 1416 ms |
| 保存完整草稿 | PATCH | `/api/v1/versions/v_e843c290cd70` | 200 | 200 | PASS | 1599 ms |

![PUB-01 截图](screenshots\PUB-01.png)

### PUB-02 提交预览、正式提交与新版本草稿 — PASS

- 能力：发布与版本
- 预期：预览可提交，提交进入 PENDING，版本可删
- 耗时：8.3 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 提交前预览 | POST | `/api/v1/versions/v_e843c290cd70/submit-preview` | 200 | 200 | PASS | 1061 ms |
| 正式提交审核 | POST | `/api/v1/versions/v_e843c290cd70/submit` | 200 | 200 | PASS | 1297 ms |
| 创建新版本草稿 | POST | `/api/v1/tools/t_7a467a18557c/versions` | 201 | 201 | PASS | 1996 ms |
| 读取新版本草稿 | GET | `/api/v1/versions/v_0fbcc57fcf15` | 200 | 200 | PASS | 2249 ms |
| 删除新版本草稿 | DELETE | `/api/v1/versions/v_0fbcc57fcf15` | 204 | 204 | PASS | 1396 ms |

![PUB-02 截图](screenshots\PUB-02.png)

### APV-01 审核队列、预览、通过与否决权限 — PASS

- 能力：审批
- 预期：独立审核人通过；无审核权负责人 403
- 耗时：6.7 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_chen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1112 ms |
| 审核人待办 | GET | `/api/v1/approvals` | 200 | 200 | PASS | 1066 ms |
| 审核预览 | GET | `/api/v1/approvals/ap_0b47bb29fc74` | 200 | 200 | PASS | 1923 ms |
| 审核通过并上架 | POST | `/api/v1/approvals/ap_0b47bb29fc74/decision` | 200 | 200 | PASS | 1217 ms |
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 546 ms |
| 无审核权的负责人尝试审批 | POST | `/api/v1/approvals/ap_19/decision` | 403 | 403 | PASS | 601 ms |

![APV-01 截图](screenshots\APV-01.png)

### DWN-01 下载授权、真实文件下载与摘要校验 — PASS

- 能力：下载与分发
- 预期：点击下载文件，SHA-256/大小一致，计数 1
- 耗时：6.7 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_liang | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1059 ms |
| 新工具详情 | GET | `/api/v1/tools/t_7a467a18557c` | 200 | 200 | PASS | 1110 ms |
| 申请下载引用 | POST | `/api/v1/tools/t_7a467a18557c/downloads` | 201 | 201 | PASS | 1150 ms |
| 点击下载文件内容 | GET | `/api/v1/downloads/dl_7bfcb8561230/content` | 200 | 200 | PASS | 2660 ms |
| 核对下载计数 | GET | `/api/v1/tools/t_7a467a18557c` | 200 | 200 | PASS | 471 ms |

![DWN-01 截图](screenshots\DWN-01.png)

### LIF-01 归档并退出集市 — PASS

- 能力：生命周期与移交
- 预期：归档 200，普通读者 404，列表消失
- 耗时：5.8 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1084 ms |
| 归档前读取工具 | GET | `/api/v1/tools/t_7a467a18557c` | 200 | 200 | PASS | 1102 ms |
| 归档工具 | POST | `/api/v1/tools/t_7a467a18557c/archive` | 200 | 200 | PASS | 1178 ms |
| 登录 p_liang | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 547 ms |
| 归档后普通读者不可见 | GET | `/api/v1/tools/t_7a467a18557c` | 404 | 404 | PASS | 480 ms |
| 归档后集市列表 | GET | `/api/v1/tools` | 200 | 200 | PASS | 1108 ms |

![LIF-01 截图](screenshots\LIF-01.png)

### ORG-01 部门、成员、任职查询与主属建立 — PASS

- 能力：组织与调岗
- 预期：目录可读，待分配人员变为财务部在职
- 耗时：8.9 s；操作 7 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1061 ms |
| 部门目录 | GET | `/api/v1/departments` | 200 | 200 | PASS | 1080 ms |
| 研发部成员 | GET | `/api/v1/departments/dep_dev/members` | 200 | 200 | PASS | 1201 ms |
| 任职列表 | GET | `/api/v1/assignments` | 200 | 200 | PASS | 2118 ms |
| 为待分配人员建立主属 | POST | `/api/v1/memberships` | 201 | 201 | PASS | 1361 ms |
| 登录 p_new | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 581 ms |
| 新成员读取自己 | GET | `/api/v1/me` | 200 | 200 | PASS | 1291 ms |

![ORG-01 截图](screenshots\ORG-01.png)

### ORG-02 部门创建、改名、移动、停用 — PASS

- 能力：组织与调岗
- 预期：路径更新为研发→运营，空节点可停用
- 耗时：11.1 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1071 ms |
| 创建部门 | POST | `/api/v1/departments` | 201 | 201 | PASS | 1203 ms |
| 部门改名 | PATCH | `/api/v1/departments/dep_23d4a918eafe` | 200 | 200 | PASS | 2039 ms |
| 移动影响预览 | POST | `/api/v1/departments/dep_23d4a918eafe/move-preview` | 200 | 200 | PASS | 2060 ms |
| 执行部门移动 | POST | `/api/v1/departments/dep_23d4a918eafe/move` | 200 | 200 | PASS | 2101 ms |
| 停用空部门 | POST | `/api/v1/departments/dep_23d4a918eafe/deactivate` | 200 | 200 | PASS | 2320 ms |

![ORG-02 截图](screenshots\ORG-02.png)

### ROLE-01 角色改名影响预览与视角联动 — PASS

- 能力：角色与审计
- 预期：改名后原任职范围/动作不变，显示名更新
- 耗时：7.2 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1204 ms |
| 角色目录 | GET | `/api/v1/roles` | 200 | 200 | PASS | 1102 ms |
| 改名前影响预览 | GET | `/api/v1/roles/r_lead/rename-impact` | 200 | 200 | PASS | 1404 ms |
| 修改角色显示名 | PATCH | `/api/v1/roles/r_lead/display-name` | 200 | 200 | PASS | 1490 ms |
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 580 ms |
| 改名后读取视角 | GET | `/api/v1/me/views` | 200 | 200 | PASS | 1173 ms |

![ROLE-01 截图](screenshots\ROLE-01.png)

### ROLE-02 角色复制/策略/停用、任职授予/收回、审计 — PASS

- 能力：角色与审计
- 预期：全部 200/201，审计含改名与授权
- 耗时：13.5 s；操作 8 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1076 ms |
| 创建角色 | POST | `/api/v1/roles` | 201 | 201 | PASS | 1131 ms |
| 复制角色 | POST | `/api/v1/roles/r_lead/clone` | 201 | 201 | PASS | 2104 ms |
| 调整角色策略 | PUT | `/api/v1/roles/r_7b18d4cf7e6f/policy` | 200 | 200 | PASS | 2030 ms |
| 停用无成员角色 | POST | `/api/v1/roles/r_7b18d4cf7e6f/disable` | 200 | 200 | PASS | 1978 ms |
| 授予任职 | POST | `/api/v1/assignments` | 201 | 201 | PASS | 1392 ms |
| 收回任职 | POST | `/api/v1/assignments/a_18d6ab43f581/revoke` | 200 | 200 | PASS | 2215 ms |
| 变动记录 | GET | `/api/v1/audits` | 200 | 200 | PASS | 1344 ms |

![ROLE-02 截图](screenshots\ROLE-02.png)

### DOM-01 领域创建、改名、排序、迁移停用 — PASS

- 能力：领域管理
- 预期：迁移 0 个工具，目录 ETag 生效
- 耗时：12.8 s；操作 9 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1059 ms |
| 领域目录 | GET | `/api/v1/domains` | 200 | 200 | PASS | 1164 ms |
| 创建领域 | POST | `/api/v1/domains` | 201 | 201 | PASS | 1170 ms |
| 领域改名 | PATCH | `/api/v1/domains/domain_438e6eec57cf` | 200 | 200 | PASS | 2099 ms |
| 读取目录 ETag | GET | `/api/v1/domains` | 200 | 200 | PASS | 485 ms |
| 原子保存领域顺序 | PUT | `/api/v1/domains/order` | 200 | 200 | PASS | 2258 ms |
| 迁移影响预览 | POST | `/api/v1/domains/domain_438e6eec57cf/migration-preview` | 200 | 200 | PASS | 1453 ms |
| 迁移并停用领域 | POST | `/api/v1/domains/domain_438e6eec57cf/migrate-and-delete` | 200 | 200 | PASS | 2299 ms |
| 核对领域已停用 | GET | `/api/v1/domains` | 200 | 200 | PASS | 525 ms |

![DOM-01 截图](screenshots\DOM-01.png)

### DASH-01 个人与创作者驾驶舱 — PASS

- 能力：七类驾驶舱
- 预期：有效使用 3 次，作品指标与退回待办
- 耗时：3.1 s；操作 3 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1039 ms |
| 个人驾驶舱 | GET | `/api/v1/dashboards/personal` | 200 | 200 | PASS | 1154 ms |
| 创作者驾驶舱 | GET | `/api/v1/dashboards/creator` | 200 | 200 | PASS | 591 ms |

![DASH-01 截图](screenshots\DASH-01.png)

### DASH-02 部门、组织与运营驾驶舱 — PASS

- 能力：七类驾驶舱
- 预期：内部应用 5 次/覆盖率 0.6667，运营有审批任务
- 耗时：4.9 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1098 ms |
| 部门驾驶舱·内部应用 | GET | `/api/v1/dashboards/department` | 200 | 200 | PASS | 1202 ms |
| 部门驾驶舱·对外贡献 | GET | `/api/v1/dashboards/department` | 200 | 200 | PASS | 595 ms |
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 532 ms |
| 组织总览 | GET | `/api/v1/dashboards/organization` | 200 | 200 | PASS | 661 ms |
| 部门运营工作台 | GET | `/api/v1/dashboards/operations` | 200 | 200 | PASS | 604 ms |

![DASH-02 截图](screenshots\DASH-02.png)

### DASH-03 平台与应用驾驶舱 — PASS

- 能力：七类驾驶舱
- 预期：平台指标正常，应用请求未接入
- 耗时：3.5 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhao | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1089 ms |
| 平台运营工作台 | GET | `/api/v1/dashboards/platform` | 200 | 200 | PASS | 1081 ms |
| 登录 p_he | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 549 ms |
| 应用工作台 | GET | `/api/v1/dashboards/application` | 200 | 200 | PASS | 560 ms |

![DASH-03 截图](screenshots\DASH-03.png)

### STAT-01 统计口径、三类排行、积分规则与元数据 — PASS

- 能力：统计排行与元数据
- 预期：分子=数值，口碑 4.6，部门低样本隐藏
- 耗时：8.3 s；操作 7 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1051 ms |
| 指标口径与分组 | GET | `/api/v1/statistics` | 200 | 200 | PASS | 1207 ms |
| 工具口碑榜 | GET | `/api/v1/rankings` | 200 | 200 | PASS | 2045 ms |
| 个人贡献榜 | GET | `/api/v1/rankings` | 200 | 200 | PASS | 740 ms |
| 部门应用榜与低样本隐藏 | GET | `/api/v1/rankings` | 200 | 200 | PASS | 714 ms |
| 积分规则 | GET | `/api/v1/score-rules/v1` | 200 | 200 | PASS | 1060 ms |
| 前端约束元数据 | GET | `/api/v1/meta` | 200 | 200 | PASS | 1226 ms |

![STAT-01 截图](screenshots\STAT-01.png)

### ORG-03 调岗影响预览与执行 — PASS

- 能力：组织与调岗
- 预期：主属改为研发部，运营部任职保留
- 耗时：7.2 s；操作 6 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1087 ms |
| 调岗影响预览 | POST | `/api/v1/memberships/m_p_zhou/transfer-preview` | 200 | 200 | PASS | 1165 ms |
| 执行调岗 | POST | `/api/v1/memberships/m_p_zhou/transfer` | 200 | 200 | PASS | 2096 ms |
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 557 ms |
| 调岗后读取主属 | GET | `/api/v1/me` | 200 | 200 | PASS | 1001 ms |
| 调岗后保留运营部任职 | GET | `/api/v1/me/views` | 200 | 200 | PASS | 1000 ms |

![ORG-03 截图](screenshots\ORG-03.png)

### LIF-02 资产移交双确认与重新审批 — PASS

- 能力：生命周期与移交
- 预期：双方确认后才审批，归属切到研发部
- 耗时：8.9 s；操作 10 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1077 ms |
| 发起资产移交 | POST | `/api/v1/tools/t_pdf/transfers` | 201 | 201 | PASS | 1211 ms |
| 登录 p_sun | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 516 ms |
| 交出方确认 | POST | `/api/v1/transfers/tr_99b5b9a11748/confirm` | 200 | 200 | PASS | 1113 ms |
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 515 ms |
| 接收方确认 | POST | `/api/v1/transfers/tr_99b5b9a11748/confirm` | 200 | 200 | PASS | 524 ms |
| 登录 p_chen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 556 ms |
| 新范围审批生效 | POST | `/api/v1/approvals/ap_0a799adb578d/decision` | 200 | 200 | PASS | 1445 ms |
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 563 ms |
| 移交后的归属 | GET | `/api/v1/tools/t_pdf` | 200 | 200 | PASS | 1131 ms |

![LIF-02 截图](screenshots\LIF-02.png)

### EVT-01 用量回传去重、冲突与受众 — PASS

- 能力：用量回传
- 预期：201→200 duplicate→409→403
- 耗时：3.8 s；操作 5 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 退出登录 | POST | `/api/v1/auth/logout` | 204 | 204 | PASS | 982 ms |
| 回传有效使用 | POST | `/api/v1/usage-events` | 201 | 201 | PASS | 1120 ms |
| 重复回传同一事件 | POST | `/api/v1/usage-events` | 200 | 200 | PASS | 497 ms |
| 同 event_id 不同内容 | POST | `/api/v1/usage-events` | 409 | 409 | PASS | 482 ms |
| 未授权部门回传使用 | POST | `/api/v1/usage-events` | 403 | 403 | PASS | 436 ms |

![EVT-01 截图](screenshots\EVT-01.png)

### MCP-01 MCP 初始化、工具列表与检索调用 — PASS

- 能力：MCP 入口
- 预期：协议版本正确，检索返回表格合并助手
- 耗时：3.4 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_zhou | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1044 ms |
| MCP initialize | POST | `/mcp` | 200 | 200 | PASS | 1115 ms |
| MCP tools/list | POST | `/mcp` | 200 | 200 | PASS | 533 ms |
| MCP tools/call | POST | `/mcp` | 200 | 200 | PASS | 486 ms |

![MCP-01 截图](screenshots\MCP-01.png)

### IDEM-01 幂等键重放与同键冲突 — PASS

- 能力：边界与负向
- 预期：同键同内容复用，同键异内容 409
- 耗时：3.4 s；操作 4 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1115 ms |
| 首次写入 | POST | `/api/v1/tools` | 201 | 201 | PASS | 1120 ms |
| 同键重放 | POST | `/api/v1/tools` | 201 | 201 | PASS | 480 ms |
| 同键不同内容 | POST | `/api/v1/tools` | 409 | 409 | PASS | 485 ms |

![IDEM-01 截图](screenshots\IDEM-01.png)

### NEG-01 缺少幂等键、过期 ETag 与紧急下架 — PASS

- 能力：边界与负向
- 预期：400/412/200，下架后 404
- 耗时：7.9 s；操作 7 次

| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |
|---|---|---|---:|---:|---|---:|
| 登录 p_lin | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 1049 ms |
| 缺少幂等键 | POST | `/api/v1/tools` | 400 | 400 | PASS | 1117 ms |
| 过期 If-Match | PATCH | `/api/v1/versions/v_draft` | 412 | 412 | PASS | 2039 ms |
| 登录 p_shen | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 517 ms |
| 紧急下架工具 | POST | `/api/v1/tools/t_excel/suspend` | 200 | 200 | PASS | 1226 ms |
| 登录 p_sun | POST | `/api/v1/auth/dev-login` | 200 | 200 | PASS | 562 ms |
| 下架后员工不可见 | GET | `/api/v1/tools/t_excel` | 404 | 404 | PASS | 1089 ms |

![NEG-01 截图](screenshots\NEG-01.png)

## 未点击的 Swagger 操作

以下操作未在本次浏览器用例中直接点击（多为同一能力的参数变体或未被前端流程使用的补充路由）：

- `GET /api/v1/applications`
- `GET /api/v1/applications/{app_id}`
- `GET /api/v1/applications/{app_id}/grants`
- `GET /api/v1/applications/{app_id}/requests`
- `GET /api/v1/applications/{app_id}/tools`
- `GET /api/v1/applications/{app_id}/tools/{tool_id}`
- `GET /api/v1/applications/{app_id}/tools/{tool_id}/versions`
- `POST /api/v1/applications`
- `POST /api/v1/applications/{app_id}/grants`
- `POST /api/v1/applications/{app_id}/pause`
- `POST /api/v1/applications/{app_id}/resume`
- `POST /api/v1/applications/{app_id}/rotate-key`
- `POST /api/v1/applications/{app_id}/tools/{tool_id}/downloads`
- `POST /api/v1/grants/{grant_id}/revoke`

## 控制台与网络

- 非预期控制台错误：**0**
- 预期内 HTTP 4xx 资源提示：**13**（负向用例故意触发 401/403/404/409/412）
- 页面脚本错误：**0**
- 请求失败：**0**

## 证据与限制

- 所有步骤均通过 Swagger UI 的 “Try it out → 填表 → Execute” 真实点击触发；响应为浏览器实际 HTTP 响应。
- 写操作所需的 `Idempotency-Key`、`X-Assignment-Id`、`If-Match` 由 Playwright 在浏览器请求层注入，模拟前端请求层。
- 前端 Vue 应用目前仍是本机 Demo，尚未接 HTTP；浏览器验收以 Swagger UI 作为后端真实可交互界面。
- 下载用例点击 Swagger 的 “Download file” 链接，并对落盘文件与接口返回的 SHA-256/大小做校验。
- 服务端使用一次性 SQLite 数据库与夹具数据；每轮运行前自动清空，结果可重复。
