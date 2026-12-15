"""Browser acceptance cases executed through Swagger UI's real forms."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .driver import SwaggerDriver

CAPABILITIES = {
    "AUTH": "认证与会话",
    "CAT": "工具集市与详情",
    "INT": "收藏与评价",
    "SPACE": "我的空间与消息",
    "PUB": "发布与版本",
    "APV": "审批",
    "DWN": "下载与分发",
    "LIF": "生命周期与移交",
    "ORG": "组织与调岗",
    "ROLE": "角色与审计",
    "DOM": "领域管理",
    "DASH": "七类驾驶舱",
    "STAT": "统计排行与元数据",
    "EVT": "用量回传",
    "MCP": "MCP 入口",
    "NEG": "边界与负向",
}


def _reset(d: SwaggerDriver) -> None:
    d.state.update(
        assignment=None,
        if_match=None,
        app_key=None,
        inject_idempotency=True,
        fixed_idempotency_key=None,
    )


def _code(result) -> str:
    return (result.data or {}).get("code", "")


def _ids(items) -> set[str]:
    return {item.get("id") for item in items or []}


# --- AUTH ----------------------------------------------------------------


def auth_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.execute("GET", "/api/v1/health", label="健康检查")
    d.login("p_zhou")
    session = d.execute("GET", "/api/v1/auth/session", label="读取当前会话")
    assert session.data["authenticated"] is True
    assert session.data["person"]["id"] == "p_zhou"
    me = d.execute("GET", "/api/v1/me", label="读取当前员工")
    assert me.data["display_name"] == "周禾"
    assert me.data["status"] == "ACTIVE"
    assert me.data["department"]["name"] == "维护系统部"
    assert me.data["organization"]["time_zone"] == "Asia/Shanghai"
    assert me.data["upload_policy"]["max_bytes"] > 0
    views = d.execute("GET", "/api/v1/me/views", label="读取可用视角")
    templates = {view["template_key"] for view in views.data["items"]}
    assert templates == {"personal", "department"}, templates
    department = next(
        view for view in views.data["items"] if view["template_key"] == "department"
    )
    assert department["scope_label"] == "维护系统部"
    assert "stats.department" in department["actions"]


def auth_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    d.logout()
    unauthorized = d.execute(
        "GET", "/api/v1/me", expected=401, label="未登录访问 /me"
    )
    assert _code(unauthorized) == "UNAUTHENTICATED"


def auth_03(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_new")
    me = d.execute("GET", "/api/v1/me", label="待分配人员查看自己")
    assert me.data["status"] == "UNASSIGNED"
    assert me.data["department"] is None
    denied = d.execute(
        "POST",
        "/api/v1/tools",
        expected=403,
        body={"kind": "SKILL"},
        label="待分配人员尝试建稿",
    )
    assert _code(denied) == "PRIMARY_MEMBERSHIP_REQUIRED"


# --- CATALOG -------------------------------------------------------------


def cat_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    listing = d.execute(
        "GET",
        "/api/v1/tools",
        params={"include_facets": True, "limit": 100},
        label="集市列表带分面",
    )
    assert listing.data["total"] == 4, listing.text
    assert len(listing.data["items"]) == 4
    assert sum(item["count"] for item in listing.data["facets"]["domains"]) == 4
    downloads = d.execute(
        "GET",
        "/api/v1/tools",
        params={"sort": "downloads", "limit": 100},
        label="按下载排序",
    )
    assert downloads.data["items"][0]["id"] == "t_sheet"
    search = d.execute(
        "GET",
        "/api/v1/tools",
        params={"q": "表格", "limit": 100},
        label="搜索“表格”",
    )
    assert search.data["total"] >= 1
    assert "t_sheet" in _ids(search.data["items"])


def cat_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    detail = d.execute(
        "GET", "/api/v1/tools/{tool_id}", params={"tool_id": "t_sheet"}, label="工具详情"
    )
    assert detail.data["name"] == "表格合并助手"
    assert detail.data["stats"]["downloads"] == 3
    assert detail.data["stats"]["downloaders"] == 2
    assert detail.data["stats"]["favorites"] == 2
    assert detail.data["stats"]["rating_avg"] == 5.0
    assert detail.data["audience"]["mode"] == "SELECTED"
    assert detail.data["my_favorite"] is True
    assert "tools.download" in detail.data["actions"]
    assert detail.headers.get("etag") == '"1"'

    versions = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}/versions",
        params={"tool_id": "t_sheet"},
        label="已批准版本列表",
    )
    assert versions.data["total"] == 1
    assert versions.data["items"][0]["id"] == "v_12"
    assert versions.data["items"][0]["distributable"] is True
    assert versions.data["items"][0]["sha256"]

    reviews = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}/reviews",
        params={"tool_id": "t_sheet"},
        label="评价列表",
    )
    assert reviews.data["total"] == 1
    assert reviews.data["rating_avg"] == 5.0


def cat_03(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_wang")
    listing = d.execute("GET", "/api/v1/tools", label="DCN园区维护部查看集市")
    assert listing.data["total"] == 1, listing.text
    assert listing.data["items"][0]["id"] == "t_figma"
    missing = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        expected=404,
        params={"tool_id": "t_sheet"},
        label="DCN园区维护部访问受限工具深链",
    )
    assert _code(missing) == "NOT_FOUND"
    search = d.execute(
        "GET",
        "/api/v1/tools",
        params={"q": "表格", "limit": 100},
        label="DCN园区维护部搜索受限工具",
    )
    assert search.data["total"] == 0


def cat_04(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    opened = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/link-opens",
        params={"tool_id": "t_figma"},
        body={"version_id": "v_figma"},
        label="打开外链型工具",
    )
    assert opened.data["https_url"] == "https://example.org/figma-mcp"
    detail = d.execute(
        "GET", "/api/v1/tools/{tool_id}", params={"tool_id": "t_figma"}, label="核对外链访问计数"
    )
    assert detail.data["stats"]["link_opens"] >= 1


# --- INTERACTIONS --------------------------------------------------------


def int_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    first = d.execute(
        "PUT", "/api/v1/tools/{tool_id}/favorite", params={"tool_id": "t_sheet"}, label="收藏工具"
    )
    assert first.data["favorites"] == 2
    repeat = d.execute(
        "PUT", "/api/v1/tools/{tool_id}/favorite", params={"tool_id": "t_sheet"}, label="重复收藏"
    )
    assert repeat.data["favorites"] == 2
    removed = d.execute(
        "DELETE",
        "/api/v1/tools/{tool_id}/favorite",
        params={"tool_id": "t_sheet"},
        label="取消收藏",
    )
    assert removed.data["favorites"] == 1
    restored = d.execute(
        "PUT", "/api/v1/tools/{tool_id}/favorite", params={"tool_id": "t_sheet"}, label="恢复收藏"
    )
    assert restored.data["favorites"] == 2


def int_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    current = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}/reviews",
        params={"tool_id": "t_sheet"},
        label="读取我的评价",
    )
    assert current.data["my_review"]["etag"] == '"1"'
    d.state["if_match"] = '"1"'
    updated = d.execute(
        "PUT",
        "/api/v1/tools/{tool_id}/reviews/me",
        params={"tool_id": "t_sheet"},
        body={"version_id": "v_12", "score": 4, "text": "由 5 星改为 4 星"},
        label="评价改为 4 星",
    )
    assert updated.data["rating_avg"] == 4.0
    assert updated.data["review_count"] == 1
    d.state["if_match"] = updated.data["my_review"]["etag"]
    downgraded = d.execute(
        "PUT",
        "/api/v1/tools/{tool_id}/reviews/me",
        params={"tool_id": "t_sheet"},
        body={"version_id": "v_12", "score": 3, "text": "降到 3 星"},
        label="评价降为 3 星",
    )
    assert downgraded.data["rating_avg"] == 3.0
    assert downgraded.data["review_count"] == 1
    listing = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}/reviews",
        params={"tool_id": "t_sheet"},
        label="核对降星后的均分",
    )
    assert listing.data["rating_avg"] == 3.0
    d.state["if_match"] = downgraded.data["my_review"]["etag"]
    removed = d.execute(
        "DELETE",
        "/api/v1/tools/{tool_id}/reviews/me",
        params={"tool_id": "t_sheet"},
        label="撤销评价",
    )
    assert removed.data["review_count"] == 0
    assert removed.data["rating_avg"] is None
    d.state["if_match"] = None


def int_03(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    favorite = d.execute(
        "PUT",
        "/api/v1/tools/{tool_id}/favorite",
        params={"tool_id": "t_sheet"},
        expected=403,
        label="作者收藏自己的工具",
    )
    assert _code(favorite) == "SELF_ACTION_FORBIDDEN"
    review = d.execute(
        "PUT",
        "/api/v1/tools/{tool_id}/reviews/me",
        params={"tool_id": "t_sheet"},
        expected=403,
        body={"version_id": "v_12", "score": 5, "text": "自评"},
        label="作者评价自己的工具",
    )
    assert _code(review) == "SELF_ACTION_FORBIDDEN"


# --- SPACE / NOTIFICATIONS ----------------------------------------------


def space_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    tools = d.execute(
        "GET", "/api/v1/me/tools", params={"relation": "creator"}, label="我的发布"
    )
    assert tools.data["items"]
    sheet = next(item for item in tools.data["items"] if item["id"] == "t_sheet")
    assert sheet["status"] == "LISTED"
    code = next(item for item in tools.data["items"] if item["id"] == "t_code")
    assert code["returned_reason"] == "请补充工具读取的文件范围。"
    drafts = d.execute("GET", "/api/v1/me/drafts", label="草稿箱")
    assert drafts.data["total"] >= 2
    d.execute("GET", "/api/v1/me/favorites", label="我的收藏")
    d.execute("GET", "/api/v1/me/reviews", label="我的评价")
    d.execute("GET", "/api/v1/me/recent-tools", label="最近使用")
    contributions = d.execute("GET", "/api/v1/me/contributions", label="我的积分账本")
    assert contributions.data["total"] >= 1


def space_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    inbox = d.execute("GET", "/api/v1/me/notifications", label="消息列表")
    assert inbox.data["unread_count"] >= 1, inbox.text
    unread = next(item for item in inbox.data["items"] if item["read_at"] is None)
    read = d.execute(
        "PUT",
        "/api/v1/me/notifications/{notification_id}/read",
        params={"notification_id": unread["id"]},
        label="单条标记已读",
    )
    assert read.data["unread_count"] == inbox.data["unread_count"] - 1
    all_read = d.execute(
        "POST",
        "/api/v1/me/notifications/read-all",
        body={},
        label="全部标记已读",
    )
    assert all_read.data["unread_count"] == 0


# --- PUBLISHING ----------------------------------------------------------


def pub_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    created = d.execute(
        "POST",
        "/api/v1/tools",
        expected=201,
        body={
            "kind": "UTILITY",
            "name": "浏览器合并器",
            "summary": "E2E 验证用途",
            "domain_id": "domain_data",
        },
        label="创建工具草稿",
    )
    d.context["tool_id"] = created.data["tool_id"]
    d.context["version_id"] = created.data["version_id"]

    uploaded = d.execute(
        "POST",
        "/api/v1/artifacts",
        expected=201,
        files=str(d.context["upload_file"]),
        label="上传附件",
    )
    d.context["artifact_id"] = uploaded.data["id"]
    assert uploaded.data["check_state"] == "PASSED"
    assert len(uploaded.data["sha256"]) == 64

    artifact = d.execute(
        "GET",
        "/api/v1/artifacts/{artifact_id}",
        params={"artifact_id": d.context["artifact_id"]},
        label="查询附件检查结果",
    )
    assert artifact.data["check_state"] == "PASSED"

    d.state["if_match"] = '"1"'
    patched = d.execute(
        "PATCH",
        "/api/v1/versions/{version_id}",
        params={"version_id": d.context["version_id"]},
        body={
            "name": "浏览器合并器",
            "summary": "E2E 验证用途",
            "instructions": "打开后选择文件，核对表头再导出。",
            "semver": "1.0.0",
            "domain_id": "domain_data",
            "tags": ["E2E", "合并"],
            "source": {"type": "FILE", "artifact_id": d.context["artifact_id"]},
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读所选文件",
                "platform": "Windows",
                "entrypoint": "打开合并器",
            },
            "audience": {"mode": "OWNER_ONLY"},
            "step": "audience",
        },
        label="保存完整草稿",
    )
    assert patched.data["state"] == "DRAFT"
    assert patched.data["revision"] == 2
    assert patched.data["source"]["type"] == "FILE"
    d.state["if_match"] = None


def pub_02(d: SwaggerDriver) -> None:
    preview = d.execute(
        "POST",
        "/api/v1/versions/{version_id}/submit-preview",
        params={"version_id": d.context["version_id"]},
        label="提交前预览",
    )
    assert preview.data["can_submit"] is True, preview.text
    assert preview.data["reviewer_status"] == "AVAILABLE"
    assert preview.data["approval_scope"]["id"] == "dep_dev"
    assert preview.data["ownership_changed"] is False
    d.context["preview_id"] = preview.data["preview_id"]

    d.state["if_match"] = '"2"'
    submitted = d.execute(
        "POST",
        "/api/v1/versions/{version_id}/submit",
        params={"version_id": d.context["version_id"]},
        body={"preview_id": d.context["preview_id"], "confirm_ownership": False},
        label="正式提交审核",
    )
    assert submitted.data["state"] == "PENDING"
    assert submitted.data["approval"]["state"] == "OPEN"
    d.context["approval_id"] = submitted.data["approval"]["id"]
    d.state["if_match"] = None

    second = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/versions",
        params={"tool_id": d.context["tool_id"]},
        expected=201,
        body={"semver": "1.1.0", "change_note": "E2E 新版本草稿"},
        label="创建新版本草稿",
    )
    next_version = second.data["version_id"]
    detail = d.execute(
        "GET",
        "/api/v1/versions/{version_id}",
        params={"version_id": next_version},
        label="读取新版本草稿",
    )
    assert detail.data["state"] == "DRAFT"
    d.state["if_match"] = '"1"'
    d.execute(
        "DELETE",
        "/api/v1/versions/{version_id}",
        params={"version_id": next_version},
        expected=204,
        label="删除新版本草稿",
    )
    d.state["if_match"] = None


# --- APPROVAL / DOWNLOAD / LIFECYCLE ------------------------------------


def apv_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_chen")
    d.state["assignment"] = "a_chen_review"
    queue = d.execute(
        "GET",
        "/api/v1/approvals",
        params={"state": "OPEN"},
        label="审核人待办",
    )
    assert d.context["approval_id"] in _ids(queue.data["items"])
    detail = d.execute(
        "GET",
        "/api/v1/approvals/{approval_id}",
        params={"approval_id": d.context["approval_id"]},
        label="审核预览",
    )
    assert detail.data["declaration"]["name"] == "浏览器合并器"
    assert detail.data["declaration"]["source"]["artifact"]["check_state"] == "PASSED"

    d.state["if_match"] = '"1"'
    approved = d.execute(
        "POST",
        "/api/v1/approvals/{approval_id}/decision",
        params={"approval_id": d.context["approval_id"]},
        body={"decision": "approve"},
        label="审核通过并上架",
    )
    assert approved.data["state"] == "APPROVED"
    assert approved.data["version_state"] == "APPROVED"
    d.state["if_match"] = None

    d.login("p_zhou")
    d.state["assignment"] = "a_zhou_ops"
    d.state["if_match"] = '"1"'
    denied = d.execute(
        "POST",
        "/api/v1/approvals/{approval_id}/decision",
        params={"approval_id": "ap_19"},
        expected=403,
        body={"decision": "approve"},
        label="无审核权的负责人尝试审批",
    )
    assert _code(denied) == "REVIEW_FORBIDDEN"
    d.state["if_match"] = None


def dwn_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_liang")
    detail = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        params={"tool_id": d.context["tool_id"]},
        label="新工具详情",
    )
    assert detail.data["current_version"]["id"] == d.context["version_id"]
    assert "tools.download" in detail.data["actions"]

    grant = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/downloads",
        params={"tool_id": d.context["tool_id"]},
        expected=201,
        body={"version_id": d.context["version_id"]},
        label="申请下载引用",
    )
    d.context["download_id"] = grant.data["download_id"]
    assert grant.data["sha256"]
    assert grant.data["size_bytes"] > 0

    content = d.execute(
        "GET",
        "/api/v1/downloads/{download_id}/content",
        params={"download_id": d.context["download_id"]},
        download=True,
        download_name="e2e-download.zip",
        label="点击下载文件内容",
    )
    assert content.download is not None
    assert content.download["sha256"] == grant.data["sha256"]
    assert content.download["size_bytes"] == grant.data["size_bytes"]
    assert content.headers.get("x-content-sha256") == grant.data["sha256"]

    refreshed = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        params={"tool_id": d.context["tool_id"]},
        label="核对下载计数",
    )
    assert refreshed.data["stats"]["downloads"] == 1
    assert refreshed.data["stats"]["downloaders"] == 1


def lif_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    detail = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        params={"tool_id": d.context["tool_id"]},
        label="归档前读取工具",
    )
    d.state["if_match"] = f'"{detail.data["revision"]}"'
    archived = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/archive",
        params={"tool_id": d.context["tool_id"]},
        body={"reason": "E2E 归档验证"},
        label="归档工具",
    )
    assert archived.data["status"] == "ARCHIVED"
    d.state["if_match"] = None

    d.login("p_liang")
    d.state["assignment"] = None
    missing = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        params={"tool_id": d.context["tool_id"]},
        expected=404,
        label="归档后普通读者不可见",
    )
    assert _code(missing) == "NOT_FOUND"
    listing = d.execute("GET", "/api/v1/tools", label="归档后集市列表")
    assert d.context["tool_id"] not in _ids(listing.data["items"])


# --- ORGANIZATION --------------------------------------------------------


def org_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    departments = d.execute("GET", "/api/v1/departments", label="部门目录")
    assert len(departments.data["items"]) >= 5
    members = d.execute(
        "GET",
        "/api/v1/departments/{department_id}/members",
        params={"department_id": "dep_dev"},
        label="路由器维护部成员",
    )
    assert "p_lin" in {
        item["person"]["id"] for item in members.data["items"]
    }
    assignments = d.execute("GET", "/api/v1/assignments", label="任职列表")
    assert assignments.data["total"] >= 9

    created = d.execute(
        "POST",
        "/api/v1/memberships",
        expected=201,
        body={
            "person_id": "p_new",
            "department_id": "dep_fin",
            "valid_from": datetime.now(timezone.utc).isoformat(),
        },
        label="为待分配人员建立主属",
    )
    assert created.data["department"]["id"] == "dep_fin"
    d.login("p_new")
    me = d.execute("GET", "/api/v1/me", label="新成员读取自己")
    assert me.data["status"] == "ACTIVE"
    assert me.data["department"]["id"] == "dep_fin"


def org_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    created = d.execute(
        "POST",
        "/api/v1/departments",
        expected=201,
        body={"parent_id": "dep_dev", "name": "浏览器测试组", "code": "E2E"},
        label="创建部门",
    )
    department_id = created.data["id"]
    assert created.data["path_ids"] == ["dep_root", "dep_dev", department_id]
    d.state["if_match"] = '"1"'
    renamed = d.execute(
        "PATCH",
        "/api/v1/departments/{department_id}",
        params={"department_id": department_id},
        body={"name": "浏览器测试中心"},
        label="部门改名",
    )
    assert renamed.data["name"] == "浏览器测试中心"
    assert renamed.data["revision"] == 2

    preview = d.execute(
        "POST",
        "/api/v1/departments/{department_id}/move-preview",
        params={"department_id": department_id},
        body={"new_parent_id": "dep_ops"},
        label="移动影响预览",
    )
    assert preview.data["can_execute"] is True
    d.state["if_match"] = '"2"'
    moved = d.execute(
        "POST",
        "/api/v1/departments/{department_id}/move",
        params={"department_id": department_id},
        body={
            "new_parent_id": "dep_ops",
            "preview_id": preview.data["preview_id"],
            "reason": "E2E 组织调整",
        },
        label="执行部门移动",
    )
    assert moved.data["path_ids"] == ["dep_root", "dep_ops", department_id]
    assert moved.data["revision"] == 3
    d.state["if_match"] = '"3"'
    deactivated = d.execute(
        "POST",
        "/api/v1/departments/{department_id}/deactivate",
        params={"department_id": department_id},
        body={"reason": "E2E 清理空节点"},
        label="停用空部门",
    )
    assert deactivated.data["status"] == "INACTIVE"
    d.state["if_match"] = None


# --- ROLES / AUDIT -------------------------------------------------------


def role_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    roles = d.execute("GET", "/api/v1/roles", label="角色目录")
    assert any(role["id"] == "r_lead" for role in roles.data["items"])
    impact = d.execute(
        "GET",
        "/api/v1/roles/{role_id}/rename-impact",
        params={"role_id": "r_lead"},
        label="改名前影响预览",
    )
    assert impact.data["affected_assignments"] >= 2
    assert impact.data["affected_departments"] >= 2
    d.state["if_match"] = '"1"'
    renamed = d.execute(
        "PATCH",
        "/api/v1/roles/{role_id}/display-name",
        params={"role_id": "r_lead"},
        body={"display_name": "浏览器负责人"},
        label="修改角色显示名",
    )
    assert renamed.data["display_name"] == "浏览器负责人"
    assert renamed.data["revision"] == 2
    d.state["if_match"] = None

    d.login("p_zhou")
    d.state["assignment"] = None
    views = d.execute("GET", "/api/v1/me/views", label="改名后读取视角")
    department = next(
        view for view in views.data["items"] if view["template_key"] == "department"
    )
    assert department["display_name"] == "浏览器负责人"
    assert department["scope_label"] == "维护系统部"
    assert "stats.department" in department["actions"]


def role_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    d.execute(
        "POST",
        "/api/v1/roles",
        expected=201,
        body={
            "code": "E2E_ROLE",
            "display_name": "E2E 角色",
            "permission_keys": ["self.read"],
            "template_keys": ["personal"],
        },
        label="创建角色",
    )
    cloned = d.execute(
        "POST",
        "/api/v1/roles/{role_id}/clone",
        params={"role_id": "r_lead"},
        expected=201,
        body={"code": "E2E_LEAD", "display_name": "E2E 负责人"},
        label="复制角色",
    )
    clone_id = cloned.data["id"]
    d.state["if_match"] = '"1"'
    policy = d.execute(
        "PUT",
        "/api/v1/roles/{role_id}/policy",
        params={"role_id": clone_id},
        body={"permission_keys": ["self.read"], "template_keys": ["personal"]},
        label="调整角色策略",
    )
    assert policy.data["revision"] == 2
    d.state["if_match"] = '"2"'
    disabled = d.execute(
        "POST",
        "/api/v1/roles/{role_id}/disable",
        params={"role_id": clone_id},
        label="停用无成员角色",
    )
    assert disabled.data["status"] == "DISABLED"
    d.state["if_match"] = None

    granted = d.execute(
        "POST",
        "/api/v1/assignments",
        expected=201,
        body={
            "person_id": "p_wang",
            "role_id": "r_reviewer",
            "scope_kind": "DEPARTMENT",
            "scope_id": "dep_fin",
        },
        label="授予任职",
    )
    assignment_id = granted.data["id"]
    d.state["if_match"] = '"1"'
    revoked = d.execute(
        "POST",
        "/api/v1/assignments/{assignment_id}/revoke",
        params={"assignment_id": assignment_id},
        label="收回任职",
    )
    assert revoked.data["status"] == "REVOKED"
    d.state["if_match"] = None

    audits = d.execute("GET", "/api/v1/audits", label="变动记录")
    actions = {item["action"] for item in audits.data["items"]}
    assert "role.renamed" in actions
    assert "assignment.created" in actions


# --- DOMAINS -------------------------------------------------------------


def dom_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    first = d.execute(
        "GET", "/api/v1/domains", params={"include_counts": True}, label="领域目录"
    )
    assert first.data["total"] >= 5
    created = d.execute(
        "POST",
        "/api/v1/domains",
        expected=201,
        body={"display_name": "浏览器领域", "icon_key": "layers"},
        label="创建领域",
    )
    domain_id = created.data["id"]
    d.state["if_match"] = '"1"'
    renamed = d.execute(
        "PATCH",
        "/api/v1/domains/{domain_id}",
        params={"domain_id": domain_id},
        body={"display_name": "浏览器领域二"},
        label="领域改名",
    )
    assert renamed.data["display_name"] == "浏览器领域二"
    d.state["if_match"] = None

    current = d.execute("GET", "/api/v1/domains", label="读取目录 ETag")
    catalog_etag = current.headers.get("etag")
    assert catalog_etag
    ordered_ids = [item["id"] for item in current.data["items"]]
    assert domain_id in ordered_ids
    d.state["if_match"] = catalog_etag
    reordered = d.execute(
        "PUT",
        "/api/v1/domains/order",
        body={"ordered_ids": ordered_ids},
        label="原子保存领域顺序",
    )
    assert reordered.data["total"] == len(ordered_ids)
    d.state["if_match"] = None

    migration = d.execute(
        "POST",
        "/api/v1/domains/{domain_id}/migration-preview",
        params={"domain_id": domain_id},
        body={"target_domain_id": "domain_data"},
        label="迁移影响预览",
    )
    migrated = d.execute(
        "POST",
        "/api/v1/domains/{domain_id}/migrate-and-delete",
        params={"domain_id": domain_id},
        body={
            "target_domain_id": "domain_data",
            "preview_id": migration.data["preview_id"],
        },
        label="迁移并停用领域",
    )
    assert migrated.data["migrated_tools"] == 0
    after = d.execute("GET", "/api/v1/domains", label="核对领域已停用")
    assert domain_id not in _ids(after.data["items"])


# --- DASHBOARDS ----------------------------------------------------------


def dash_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    d.state["assignment"] = "a_self_p_lin"
    personal = d.execute(
        "GET", "/api/v1/dashboards/{template_key}", params={"template_key": "personal"}, label="个人驾驶舱"
    )
    metrics = {item["key"]: item for item in personal.data["metrics"]}
    assert personal.data["scope"]["label"] == "本人"
    assert metrics["effective_runs"]["value"] == 3
    assert metrics["active_days"]["value"] == 2
    assert personal.data["trend"]
    assert personal.data["components"]

    d.state["assignment"] = "a_lin_creator"
    creator = d.execute(
        "GET", "/api/v1/dashboards/{template_key}", params={"template_key": "creator"}, label="创作者驾驶舱"
    )
    creator_metrics = {item["key"]: item for item in creator.data["metrics"]}
    assert creator_metrics["listed_tools"]["value"] >= 3
    assert creator_metrics["rating_avg"]["value"] in (None, 5.0)
    assert any(task["type"] == "RETURNED_VERSION" for task in creator.data["tasks"])


def dash_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    d.state["assignment"] = "a_zhou_ops"
    consumer = d.execute(
        "GET",
        "/api/v1/dashboards/{template_key}",
        params={"template_key": "department", "direction": "consumer"},
        label="部门驾驶舱·内部应用",
    )
    metrics = {item["key"]: item for item in consumer.data["metrics"]}
    assert metrics["effective_runs"]["value"] == 5
    assert metrics["active_users"]["value"] == 2
    assert metrics["coverage"]["value"] == 0.6667
    assert metrics["contribution"]["value"] is None
    provider = d.execute(
        "GET",
        "/api/v1/dashboards/{template_key}",
        params={"template_key": "department", "direction": "provider"},
        label="部门驾驶舱·对外贡献",
    )
    assert {item["key"]: item for item in provider.data["metrics"]}["effective_runs"]["value"] == 0

    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    organization = d.execute(
        "GET",
        "/api/v1/dashboards/{template_key}",
        params={"template_key": "organization"},
        label="组织总览",
    )
    assert organization.data["scope"]["kind"] == "ROOT"
    assert len(organization.data["department_compare"]) == 3
    assert any(
        row["data_status"] == "suppressed"
        for row in organization.data["department_compare"]
    )
    operations = d.execute(
        "GET",
        "/api/v1/dashboards/{template_key}",
        params={"template_key": "operations"},
        label="部门运营工作台",
    )
    assert any(task["type"] == "APPROVAL" for task in operations.data["tasks"])


def dash_03(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhao")
    d.state["assignment"] = "a_zhao_platform"
    platform = d.execute(
        "GET", "/api/v1/dashboards/{template_key}", params={"template_key": "platform"}, label="平台运营工作台"
    )
    assert platform.data["metrics"][0]["data_status"] == "ok"
    d.login("p_he")
    d.state["assignment"] = "a_he_app"
    application = d.execute(
        "GET", "/api/v1/dashboards/{template_key}", params={"template_key": "application"}, label="应用工作台"
    )
    assert len(application.data["applications"]) == 1
    assert {item["key"]: item for item in application.data["metrics"]}["app_requests"][
        "data_status"
    ] == "not_connected"


# --- STATISTICS / RANKINGS ----------------------------------------------


def stat_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    statistics = d.execute(
        "GET",
        "/api/v1/statistics",
        params={"metric": "effective_runs", "group_by": "department"},
        label="指标口径与分组",
    )
    assert statistics.data["value"] == statistics.data["numerator"]
    assert statistics.data["definition"]
    assert statistics.data["rows"]
    rating = d.execute(
        "GET",
        "/api/v1/rankings",
        params={
            "entity": "tool",
            "metric": "rating_avg",
            "period_mode": "current",
        },
        label="工具口碑榜",
    )
    assert rating.data["items"][0]["tool"]["id"] == "t_figma"
    assert rating.data["items"][0]["value"] == 4.6
    d.execute(
        "GET",
        "/api/v1/rankings",
        params={"entity": "person", "metric": "contribution", "period_mode": "current"},
        label="个人贡献榜",
    )
    department = d.execute(
        "GET",
        "/api/v1/rankings",
        params={
            "entity": "department",
            "metric": "coverage",
            "period_mode": "period",
        },
        label="部门应用榜与低样本隐藏",
    )
    assert all(
        item["value"] is None and item["data_status"] == "suppressed"
        for item in department.data["items"]
    )
    rules = d.execute("GET", "/api/v1/score-rules/{version}", params={"version": "v1"}, label="积分规则")
    assert len(rules.data["items"]) == 4
    meta = d.execute("GET", "/api/v1/meta", label="前端约束元数据")
    assert meta.data["limits"]["tags_max"] == 5


# --- MEMBERSHIP TRANSFER -------------------------------------------------


def org_03(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    effective_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    preview = d.execute(
        "POST",
        "/api/v1/memberships/{membership_id}/transfer-preview",
        params={"membership_id": "m_p_zhou"},
        body={"new_department_id": "dep_dev", "effective_at": effective_at},
        label="调岗影响预览",
    )
    assert preview.data["from_department"]["id"] == "dep_ops"
    assert preview.data["to_department"]["id"] == "dep_dev"
    assert preview.data["items"]
    decisions = [
        {"kind": item["kind"], "id": item["id"], "action": "RETAIN"}
        for item in preview.data["items"]
    ]
    d.state["if_match"] = '"1"'
    transferred = d.execute(
        "POST",
        "/api/v1/memberships/{membership_id}/transfer",
        params={"membership_id": "m_p_zhou"},
        body={
            "preview_id": preview.data["preview_id"],
            "new_department_id": "dep_dev",
            "effective_at": preview.data["effective_at"],
            "decisions": decisions,
            "reason": "E2E 团队调整",
        },
        label="执行调岗",
    )
    assert transferred.data["membership"]["department"]["id"] == "dep_dev"
    d.state["if_match"] = None

    d.login("p_zhou")
    me = d.execute("GET", "/api/v1/me", label="调岗后读取主属")
    assert me.data["department"]["id"] == "dep_dev"
    views = d.execute("GET", "/api/v1/me/views", label="调岗后保留维护系统部任职")
    assert any(view["scope_label"] == "维护系统部" for view in views.data["items"])


def lif_02(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    created = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/transfers",
        params={"tool_id": "t_pdf"},
        expected=201,
        body={
            "new_department_id": "dep_dev",
            "new_maintainer_id": "p_lin",
            "audience": {"mode": "OWNER_ONLY"},
            "reason": "E2E 移交",
        },
        label="发起资产移交",
    )
    transfer_id = created.data["id"]
    assert created.data["state"] == "PENDING_CONFIRM"
    d.login("p_sun")
    sender = d.execute(
        "POST",
        "/api/v1/transfers/{transfer_id}/confirm",
        params={"transfer_id": transfer_id},
        label="交出方确认",
    )
    assert sender.data["sender_confirmed"] is True
    assert sender.data["receiver_confirmed"] is False

    d.login("p_lin")
    receiver = d.execute(
        "POST",
        "/api/v1/transfers/{transfer_id}/confirm",
        params={"transfer_id": transfer_id},
        label="接收方确认",
    )
    assert receiver.data["state"] == "PENDING_APPROVAL"
    transfer_approval = receiver.data["approval"]["approval_id"]

    d.login("p_chen")
    d.state["assignment"] = "a_chen_review"
    d.state["if_match"] = '"1"'
    approved = d.execute(
        "POST",
        "/api/v1/approvals/{approval_id}/decision",
        params={"approval_id": transfer_approval},
        body={"decision": "approve"},
        label="新范围审批生效",
    )
    assert approved.data["state"] == "APPROVED"
    d.state["if_match"] = None

    d.login("p_lin")
    d.state["assignment"] = None
    detail = d.execute(
        "GET", "/api/v1/tools/{tool_id}", params={"tool_id": "t_pdf"}, label="移交后的归属"
    )
    assert detail.data["owner_department"]["id"] == "dep_dev"
    assert detail.data["maintainer"]["id"] == "p_lin"
    assert detail.data["audience"]["mode"] == "OWNER_ONLY"


# --- USAGE / MCP / IDEMPOTENCY / NEGATIVE --------------------------------


def evt_01(d: SwaggerDriver) -> None:
    _reset(d)
    if d.person:
        d.logout()
    d.state["app_key"] = "eh_demo_app_key_1"
    body = {
        "event_id": "evt-e2e-1",
        "execution_id": "run-e2e-1",
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "type": "USE_SUCCEEDED",
        "occurred_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "person_id": "p_liang",
    }
    first = d.execute(
        "POST", "/api/v1/usage-events", body=body, expected=201, label="回传有效使用"
    )
    assert first.data["duplicate"] is False
    replay = d.execute(
        "POST", "/api/v1/usage-events", body=body, label="重复回传同一事件"
    )
    assert replay.data["duplicate"] is True
    assert replay.data["fact_id"] == first.data["fact_id"]
    conflict = d.execute(
        "POST",
        "/api/v1/usage-events",
        body={**body, "version_id": "v_code"},
        expected=409,
        label="同 event_id 不同内容",
    )
    assert _code(conflict) == "EVENT_CONFLICT"
    denied = d.execute(
        "POST",
        "/api/v1/usage-events",
        body={
            "event_id": "evt-e2e-2",
            "execution_id": "run-e2e-2",
            "tool_id": "t_sheet",
            "version_id": "v_12",
            "type": "USE_SUCCEEDED",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "person_id": "p_wang",
        },
        expected=403,
        label="未授权部门回传使用",
    )
    assert _code(denied) == "OUT_OF_AUDIENCE"
    d.state["app_key"] = None


def mcp_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_zhou")
    initialize = d.execute(
        "POST",
        "/mcp",
        body={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        label="MCP initialize",
    )
    assert initialize.data["result"]["protocolVersion"] == "2025-03-26"
    tools = d.execute(
        "POST",
        "/mcp",
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        label="MCP tools/list",
    )
    names = {tool["name"] for tool in tools.data["result"]["tools"]}
    assert "search_tools" in names and "get_download_link" in names
    call = d.execute(
        "POST",
        "/mcp",
        body={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": {"q": "表格"}},
        },
        label="MCP tools/call",
    )
    items = call.data["result"]["structuredContent"]["items"]
    assert "t_sheet" in _ids(items)


def idem_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    d.state["fixed_idempotency_key"] = "e2e-fixed-key-1"
    body = {"kind": "SKILL", "name": "幂等草稿"}
    first = d.execute(
        "POST", "/api/v1/tools", expected=201, body=body, label="首次写入"
    )
    replay = d.execute(
        "POST", "/api/v1/tools", expected=201, body=body, label="同键重放"
    )
    assert first.data["tool_id"] == replay.data["tool_id"]
    assert replay.headers.get("idempotency-replayed") == "true"
    conflict = d.execute(
        "POST",
        "/api/v1/tools",
        expected=409,
        body={"kind": "MCP", "name": "不同内容"},
        label="同键不同内容",
    )
    assert _code(conflict) == "IDEMPOTENCY_KEY_REUSED"
    d.state["fixed_idempotency_key"] = None


def neg_01(d: SwaggerDriver) -> None:
    _reset(d)
    d.login("p_lin")
    d.state["inject_idempotency"] = False
    missing = d.execute(
        "POST",
        "/api/v1/tools",
        expected=400,
        body={"kind": "UTILITY"},
        label="缺少幂等键",
    )
    assert _code(missing) == "IDEMPOTENCY_KEY_REQUIRED"
    d.state["inject_idempotency"] = True

    d.state["if_match"] = '"99"'
    stale = d.execute(
        "PATCH",
        "/api/v1/versions/{version_id}",
        params={"version_id": "v_draft"},
        expected=412,
        body={"summary": "过期修订"},
        label="过期 If-Match",
    )
    assert _code(stale) == "REVISION_MISMATCH"
    d.state["if_match"] = None

    d.login("p_shen")
    d.state["assignment"] = "a_shen_admin"
    d.state["if_match"] = '"1"'
    suspended = d.execute(
        "POST",
        "/api/v1/tools/{tool_id}/suspend",
        params={"tool_id": "t_excel"},
        body={"reason": "E2E 紧急下架"},
        label="紧急下架工具",
    )
    assert suspended.data["status"] == "SUSPENDED"
    d.state["if_match"] = None
    d.state["assignment"] = None
    d.login("p_sun")
    missing = d.execute(
        "GET",
        "/api/v1/tools/{tool_id}",
        params={"tool_id": "t_excel"},
        expected=404,
        label="下架后员工不可见",
    )
    assert _code(missing) == "NOT_FOUND"


CASES = [
    ("AUTH-01", "AUTH", "员工登录、会话与视角", "登录返回 200，Cookie 生效，返回个人与部门视角", auth_01),
    ("AUTH-02", "AUTH", "退出登录与未登录拒绝", "退出 204，未登录访问 /me 返回 401", auth_02),
    ("AUTH-03", "AUTH", "待分配人员禁止投稿", "/me 显示 UNASSIGNED，建稿返回 403", auth_03),
    ("CAT-01", "CAT", "集市列表、分面、排序与搜索", "维护系统部可见 4 个工具，分面计数正确", cat_01),
    ("CAT-02", "CAT", "工具详情、版本与评价样本", "详情统计、受众、ETag 与版本一致", cat_02),
    ("CAT-03", "CAT", "DCN园区维护部隔离与深链 404", "只看到全组织工具，受限工具无任何元数据泄露", cat_03),
    ("CAT-04", "CAT", "外链型工具访问计数", "返回 HTTPS 入口并记录访问", cat_04),
    ("INT-01", "INT", "收藏幂等与取消", "重复收藏不反转，取消降到 1，再收藏恢复 2", int_01),
    ("INT-02", "INT", "评价改星、降星与撤销", "ONE 人一样本，5→4→3→撤销，均分随动", int_02),
    ("INT-03", "INT", "作者自评/自藏禁止", "两个动作均返回 403 SELF_ACTION_FORBIDDEN", int_03),
    ("SPACE-01", "SPACE", "我的发布、草稿、收藏、评价与积分", "六类个人视图均可读且有数据", space_01),
    ("SPACE-02", "SPACE", "消息列表、单条已读与全部已读", "未读数递减到 0", space_02),
    ("PUB-01", "PUB", "建稿、上传附件、保存完整草稿", "201/200，附件 PASSED，版本修订 2", pub_01),
    ("PUB-02", "PUB", "提交预览、正式提交与新版本草稿", "预览可提交，提交进入 PENDING，版本可删", pub_02),
    ("APV-01", "APV", "审核队列、预览、通过与否决权限", "独立审核人通过；无审核权负责人 403", apv_01),
    ("DWN-01", "DWN", "下载授权、真实文件下载与摘要校验", "点击下载文件，SHA-256/大小一致，计数 1", dwn_01),
    ("LIF-01", "LIF", "归档并退出集市", "归档 200，普通读者 404，列表消失", lif_01),
    ("ORG-01", "ORG", "部门、成员、任职查询与主属建立", "目录可读，待分配人员变为DCN园区维护部在职", org_01),
    ("ORG-02", "ORG", "部门创建、改名、移动、停用", "路径更新为研发→运营，空节点可停用", org_02),
    ("ROLE-01", "ROLE", "角色改名影响预览与视角联动", "改名后原任职范围/动作不变，显示名更新", role_01),
    ("ROLE-02", "ROLE", "角色复制/策略/停用、任职授予/收回、审计", "全部 200/201，审计含改名与授权", role_02),
    ("DOM-01", "DOM", "领域创建、改名、排序、迁移停用", "迁移 0 个工具，目录 ETag 生效", dom_01),
    ("DASH-01", "DASH", "个人与创作者驾驶舱", "有效使用 3 次，作品指标与退回待办", dash_01),
    ("DASH-02", "DASH", "部门、组织与运营驾驶舱", "内部应用 5 次/覆盖率 0.6667，运营有审批任务", dash_02),
    ("DASH-03", "DASH", "平台与应用驾驶舱", "平台指标正常，应用请求未接入", dash_03),
    ("STAT-01", "STAT", "统计口径、三类排行、积分规则与元数据", "分子=数值，口碑 4.6，部门低样本隐藏", stat_01),
    ("ORG-03", "ORG", "调岗影响预览与执行", "主属改为路由器维护部，维护系统部任职保留", org_03),
    ("LIF-02", "LIF", "资产移交双确认与重新审批", "双方确认后才审批，归属切到路由器维护部", lif_02),
    ("EVT-01", "EVT", "用量回传去重、冲突与受众", "201→200 duplicate→409→403", evt_01),
    ("MCP-01", "MCP", "MCP 初始化、工具列表与检索调用", "协议版本正确，检索返回表格合并助手", mcp_01),
    ("IDEM-01", "NEG", "幂等键重放与同键冲突", "同键同内容复用，同键异内容 409", idem_01),
    ("NEG-01", "NEG", "缺少幂等键、过期 ETag 与紧急下架", "400/412/200，下架后 404", neg_01),
]
