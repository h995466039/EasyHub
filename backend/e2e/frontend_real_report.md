# Easy Hub 前端真实 Playwright E2E 报告

- 时间：2026-12-16T18:15:28
- 浏览器：158.0.8127.109 · Playwright 1.66.0
- 地址：http://127.0.0.1:5173（Vite API 模式）→ http://127.0.0.1:8000（FastAPI + SQLite 夹具）
- 结果：**12/12 通过**，50 个验证步骤
- 控制台错误：0，页面错误：0，请求失败：0

| 用例 | 名称 | 结果 | 耗时 | 截图 |
|---|---|---|---|---|
| FE-01 | 登录页/错误密码/登录成功 | PASS | 1717 ms | [01-login-error.png](frontend-real/01-login-error.png) [02-login-success-market.png](frontend-real/02-login-success-market.png) |
| FE-02 | 员工集市/详情/收藏/下载/评价/我的空间 | PASS | 3177 ms | [03-employee-market.png](frontend-real/03-employee-market.png) [04-tool-detail-favorited.png](frontend-real/04-tool-detail-favorited.png) [05-workspace-my-reviews.png](frontend-real/05-workspace-my-reviews.png) |
| FE-03 | API 模式排行榜（工具/贡献者/部门） | PASS | 1300 ms | [06-rankings-tools-or-person.png](frontend-real/06-rankings-tools-or-person.png) [07-rankings-departments.png](frontend-real/07-rankings-departments.png) |
| FE-04 | 审核中心列表/详情/通过上架 | PASS | 1407 ms | [08-approval-detail.png](frontend-real/08-approval-detail.png) [09-approved-tool-in-market.png](frontend-real/09-approved-tool-in-market.png) |
| FE-05 | 系统管理部门树/成员/新增子部门 | PASS | 1058 ms | [10-org-tree-members.png](frontend-real/10-org-tree-members.png) [11-org-department-created.png](frontend-real/11-org-department-created.png) |
| FE-06 | 子部门部长部门范围隔离 | PASS | 753 ms | [12-lead-scoped-org.png](frontend-real/12-lead-scoped-org.png) |
| FE-07 | 移动端视口与导航 | PASS | 714 ms | [13-mobile-market.png](frontend-real/13-mobile-market.png) |
| FE-08 | API 模式发布工具全流程（草稿→上传→预览→提交→审核→上架） | PASS | 4437 ms | [14-publish-basic.png](frontend-real/14-publish-basic.png) [15-publish-source.png](frontend-real/15-publish-source.png) [16-publish-confirm.png](frontend-real/16-publish-confirm.png) [17-publish-submitted.png](frontend-real/17-publish-submitted.png) [18-published-tool-in-market.png](frontend-real/18-published-tool-in-market.png) |
| FE-09 | 草稿箱/删除草稿/退回稿编辑重提 | PASS | 2515 ms | [19-workspace-drafts.png](frontend-real/19-workspace-drafts.png) [20-resume-returned-draft.png](frontend-real/20-resume-returned-draft.png) [21-returned-draft-source.png](frontend-real/21-returned-draft-source.png) [22-resubmitted.png](frontend-real/22-resubmitted.png) |
| FE-10 | API 模式驾驶舱（个人运营/个人/部门/运营/组织） | PASS | 2880 ms | [23-dashboard-employee.png](frontend-real/23-dashboard-employee.png) [24-dashboard-minister-department.png](frontend-real/24-dashboard-minister-department.png) [25-dashboard-minister-operations.png](frontend-real/25-dashboard-minister-operations.png) [26-dashboard-root-organization.png](frontend-real/26-dashboard-root-organization.png) |
| FE-11 | 平台/应用/审核员角色驾驶舱入口 | PASS | 2684 ms | [27-dashboard-reviewer-operations.png](frontend-real/27-dashboard-reviewer-operations.png) |
| FE-12 | 部门树可见性/个人运营视角/成员角色显示 | PASS | 2724 ms | [28-market-root-minister-all-tools.png](frontend-real/28-market-root-minister-all-tools.png) [29-org-member-roles.png](frontend-real/29-org-member-roles.png) |
