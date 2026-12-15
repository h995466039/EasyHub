# Easy Hub 前端真实 Playwright E2E 报告

- 时间：2026-12-16T01:29:46
- 浏览器：158.0.8127.109 · Playwright 1.66.0
- 地址：http://127.0.0.1:5173（Vite API 模式）→ http://127.0.0.1:8000（FastAPI + SQLite 夹具）
- 结果：**7/7 通过**，26 个验证步骤
- 控制台错误：0，页面错误：0，请求失败：0

| 用例 | 名称 | 结果 | 耗时 | 截图 |
|---|---|---|---|---|
| FE-01 | 登录页/错误密码/登录成功 | PASS | 1513 ms | [01-login-error.png](frontend-real/01-login-error.png) [02-login-success-market.png](frontend-real/02-login-success-market.png) |
| FE-02 | 员工集市/详情/收藏/下载/评价/我的空间 | PASS | 2993 ms | [03-employee-market.png](frontend-real/03-employee-market.png) [04-tool-detail-favorited.png](frontend-real/04-tool-detail-favorited.png) [05-workspace-my-reviews.png](frontend-real/05-workspace-my-reviews.png) |
| FE-03 | API 模式排行榜（工具/贡献者/部门） | PASS | 1294 ms | [06-rankings-tools-or-person.png](frontend-real/06-rankings-tools-or-person.png) [07-rankings-departments.png](frontend-real/07-rankings-departments.png) |
| FE-04 | 审核中心列表/详情/通过上架 | PASS | 1395 ms | [08-approval-detail.png](frontend-real/08-approval-detail.png) [09-approved-tool-in-market.png](frontend-real/09-approved-tool-in-market.png) |
| FE-05 | 系统管理部门树/成员/新增子部门 | PASS | 1038 ms | [10-org-tree-members.png](frontend-real/10-org-tree-members.png) [11-org-department-created.png](frontend-real/11-org-department-created.png) |
| FE-06 | 子部门部长部门范围隔离 | PASS | 785 ms | [12-lead-scoped-org.png](frontend-real/12-lead-scoped-org.png) |
| FE-07 | 移动端视口与导航 | PASS | 697 ms | [13-mobile-market.png](frontend-real/13-mobile-market.png) |
