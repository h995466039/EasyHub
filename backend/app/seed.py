"""Pilot fixture for 数据通信维护部.

The fixture models a department tree: 数据通信维护部 (root) with three
sub-departments 路由器维护部, 维护系统部 and DCN园区维护部. Every department is
led by a 部长 (same role display name; authority differs by department level
and assignment scope). Every employee belongs to exactly one primary department
and has a pre-provisioned username/password account. All IDs and people are
fictional pilot data.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from .config import Settings
from .constants import SCORE_RULE_V1
from .models import (
    Application,
    ApplicationGrant,
    Approval,
    Artifact,
    Assignment,
    Department,
    Domain,
    Download,
    Favorite,
    Membership,
    Notification,
    Organization,
    OwnershipHistory,
    Person,
    Review,
    ReviewRevision,
    Role,
    Tool,
    ToolVersion,
    UsageFact,
)
from .security import hash_password, hash_token
from .services import access, metrics_scope, score
from .services.validation import normalize_key
from .timeutil import now_utc

ORG_ID = "org_1"
ORG_NAME = "数据通信维护部"
ROOT = "dep_root"    # 数据通信维护部（部门树根节点）
DEV = "dep_dev"      # 路由器维护部
OPS = "dep_ops"      # 维护系统部
FIN = "dep_fin"      # DCN园区维护部

# Pilot accounts share one initial password; production must rotate passwords
# or replace this local sign-in with the corporate SSO gateway.
PILOT_PASSWORD = "EasyHub" + "@" + "123"

NOW = now_utc()


def _at(days: int = 0, hours: int = 0) -> datetime:
    return NOW - timedelta(days=days, hours=hours)


def seed_all(db: OrmSession, settings: Settings, *, force: bool = False) -> bool:
    """Populate an empty database. Returns True when rows were written."""
    if db.scalar(select(func.count(Organization.id))) and not force:
        return False

    org = Organization(id=ORG_ID, display_name=ORG_NAME, time_zone=settings.time_zone)
    db.add(org)
    db.flush()

    # --- organization ----------------------------------------------------
    departments = [
        Department(id=ROOT, org_id=ORG_ID, code="ROOT", name=ORG_NAME, normalized_name=normalize_key(ORG_NAME), parent_id=None, path_ids=[ROOT]),
        Department(id=DEV, org_id=ORG_ID, code="ROUTER", name="路由器维护部", normalized_name=normalize_key("路由器维护部"), parent_id=ROOT, path_ids=[ROOT, DEV]),
        Department(id=OPS, org_id=ORG_ID, code="SYS", name="维护系统部", normalized_name=normalize_key("维护系统部"), parent_id=ROOT, path_ids=[ROOT, OPS]),
        Department(id=FIN, org_id=ORG_ID, code="DCN", name="DCN园区维护部", normalized_name=normalize_key("DCN园区维护部"), parent_id=ROOT, path_ids=[ROOT, FIN]),
    ]
    db.add_all(departments)

    for d in departments:
        d.created_at = NOW - timedelta(days=400)
        d.updated_at = NOW - timedelta(days=400)
    db.flush()

    # --- people ----------------------------------------------------------
    # (person_id, display_name, department_id, job_title, username)
    people: list[tuple[str, str, str, str | None, str]] = [
        ("p_lin", "林岚", DEV, "路由器维护工程师", "linlan"),
        ("p_zhou", "周禾", OPS, "维护系统部部长", "zhouhe"),
        ("p_wang", "王博文", FIN, "DCN园区维护部部长", "wangbowen"),
        ("p_chen", "陈子航", DEV, "路由器维护部审核员", "chenzihang"),
        ("p_xu", "许欣然", OPS, "数据通信维护部质量审核员", "xuxinran"),
        ("p_shen", "沈佳宁", ROOT, "数据通信维护部部长", "shenjianing"),
        ("p_liang", "梁晨", DEV, "路由器维护部部长", "liangchen"),
        ("p_sun", "孙悦", OPS, "维护系统部运维工程师", "sunyue"),
        ("p_zhao", "赵敏", ROOT, "平台运营专员", "zhaomin"),
        ("p_qi", "齐远", DEV, "路由器维护部工程师", "qiyuan"),
        ("p_he", "何川", DEV, "工具应用负责人", "hechuan"),
        ("p_new", "新同事", DEV, "路由器维护部工程师", "xintongshi"),
        ("p_r1", "张伟", DEV, "路由器维护工程师", "zhangwei"),
        ("p_r2", "李娜", DEV, "路由器维护工程师", "lina"),
        ("p_r3", "王强", DEV, "网络监控工程师", "wangqiang"),
        ("p_s1", "刘洋", OPS, "系统运维工程师", "liuyang"),
        ("p_s2", "陈静", OPS, "系统运维工程师", "chenjing"),
        ("p_s3", "杨帆", OPS, "系统运维工程师", "yangfan"),
        ("p_d1", "吴磊", FIN, "DCN园区运维工程师", "wulei"),
        ("p_d2", "周婷", FIN, "DCN园区运维工程师", "zhouting"),
        ("p_d3", "徐涛", FIN, "DCN园区运维工程师", "xutao"),
    ]
    pilot_password_hash = hash_password(PILOT_PASSWORD)
    for person_id, name, dept_id, title, username in people:
        db.add(
            Person(
                id=person_id,
                org_id=ORG_ID,
                display_name=name,
                job_title=title,
                username=username,
                password_hash=pilot_password_hash,
            )
        )
        if dept_id:
            db.add(
                Membership(
                    id=f"m_{person_id}",
                    org_id=ORG_ID,
                    person_id=person_id,
                    department_id=dept_id,
                    is_primary=True,
                    valid_from=NOW - timedelta(days=400),
                )
            )
    db.flush()

    # --- roles -----------------------------------------------------------
    base = ["self.read", "tools.read", "tools.create", "tools.download", "reviews.write", "favorites.write"]
    # Every 部长 has the same full department-management capability bundle.
    # Authority is bounded by the department tree: ROOT covers the whole
    # organization; DEPARTMENT covers that department and all descendants.
    minister = base + [
        "tool.stats.own",
        "tools.archive",
        "tools.suspend",
        "tools.transfer",
        "release.review",
        "ops.department",
        "directory.read",
        "departments.read",
        "departments.manage",
        "memberships.manage",
        "assignment.manage",
        "role.create",
        "role.rename",
        "role.policy.manage",
        "role.disable",
        "domains.manage",
        "audit.read",
        "stats.department",
        "stats.organization",
        "stats.person",
        "stats.compare",
        "app.manage",
        "rankings.read",
        "statistics.read",
    ]
    roles = [
        Role(id="r_staff", org_id=ORG_ID, code="STAFF", display_name="员工", management_name="员工", normalized_name=normalize_key("员工"), permission_keys=base, template_keys=["personal"]),
        Role(id="r_creator", org_id=ORG_ID, code="CREATOR", display_name="创作者", management_name="创作者", normalized_name=normalize_key("创作者"), permission_keys=base + ["tool.stats.own"], template_keys=["creator"]),
        Role(id="r_lead", org_id=ORG_ID, code="LEAD", display_name="部长", management_name="部门部长", normalized_name=normalize_key("部长"), permission_keys=minister, template_keys=["department", "operations"]),
        Role(id="r_reviewer", org_id=ORG_ID, code="REVIEWER", display_name="审核员", management_name="审核员", normalized_name=normalize_key("审核员"), permission_keys=base + ["release.review", "ops.department", "rankings.read", "statistics.read", "directory.read"], template_keys=["operations"]),
        Role(id="r_admin", org_id=ORG_ID, code="ADMIN", display_name="部长", management_name="组织部长", normalized_name=normalize_key("部长"), permission_keys=minister, template_keys=["organization", "operations"]),
        Role(id="r_platform", org_id=ORG_ID, code="PLATFORM", display_name="平台运营", management_name="平台运营", normalized_name=normalize_key("平台运营"), permission_keys=base + ["ops.platform", "audit.read", "stats.organization", "rankings.read", "statistics.read"], template_keys=["platform"]),
        Role(id="r_app", org_id=ORG_ID, code="APP_OWNER", display_name="应用负责人", management_name="应用负责人", normalized_name=normalize_key("应用负责人"), permission_keys=base + ["app.metrics"], template_keys=["application"]),
    ]
    db.add_all(roles)
    db.flush()

    # --- assignments -----------------------------------------------------
    def assign(assignment_id: str, person_id: str, role_id: str, kind: str, scope_id: str, *, descendants: bool = False, label: str | None = None) -> None:
        db.add(
            Assignment(
                id=assignment_id,
                org_id=ORG_ID,
                person_id=person_id,
                role_id=role_id,
                scope_kind=kind,
                scope_id=scope_id,
                scope_label=label,
                include_descendants=descendants,
                valid_from=NOW - timedelta(days=400),
            )
        )

    for person_id, _name, dept_id, _title, _username in people:
        if dept_id:
            assign(f"a_self_{person_id}", person_id, "r_staff", "SELF", person_id, label="本人")
    assign("a_lin_creator", "p_lin", "r_creator", "SELF", "p_lin", label="本人")
    assign("a_zhou_ops", "p_zhou", "r_lead", "DEPARTMENT", OPS, descendants=True, label="维护系统部")
    assign("a_liang_dev", "p_liang", "r_lead", "DEPARTMENT", DEV, descendants=True, label="路由器维护部")
    assign("a_wang_dcn", "p_wang", "r_lead", "DEPARTMENT", FIN, descendants=True, label="DCN园区维护部")
    assign("a_chen_review", "p_chen", "r_reviewer", "DEPARTMENT", DEV, label="路由器维护部")
    assign("a_xu_review", "p_xu", "r_reviewer", "ROOT", ROOT, label="数据通信维护部")
    assign("a_shen_admin", "p_shen", "r_admin", "ROOT", ROOT, label="数据通信维护部")
    assign("a_zhao_platform", "p_zhao", "r_platform", "ROOT", ROOT, label="数据通信维护部")
    assign("a_he_app", "p_he", "r_app", "ROOT", ROOT, label="数据通信维护部")
    db.flush()

    # --- domains ---------------------------------------------------------
    domains = [
        ("domain_office", "综合办公", "magic", 10),
        ("domain_dev", "网络运维", "terminal", 20),
        ("domain_design", "园区网络", "figma", 30),
        ("domain_data", "数据处理", "excel", 40),
        ("domain_ops", "监控调度", "chart", 50),
    ]
    for domain_id, name, icon, order in domains:
        db.add(
            Domain(
                id=domain_id,
                org_id=ORG_ID,
                display_name=name,
                normalized_name=normalize_key(name),
                icon_key=icon,
                sort_order=order,
            )
        )
    db.flush()

    # --- artifacts -------------------------------------------------------
    def make_artifact(artifact_id: str, filename: str, content: bytes, uploader: str) -> Artifact:
        target = settings.storage_dir / "artifacts" / f"{artifact_id}.bin"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        row = Artifact(
            id=artifact_id,
            org_id=ORG_ID,
            filename=filename,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            object_ref=f"artifacts/{artifact_id}.bin",
            check_state="PASSED",
            check_level="BASIC",
            policy_revision=1,
            checked_at=NOW - timedelta(days=20),
            check_reason="仅基础格式检查（扩展名、大小、非空与 SHA-256），未做内容扫描",
            uploaded_by_id=uploader,
            created_at=NOW - timedelta(days=20),
        )
        db.add(row)
        return row

    def zip_bytes(name: str, text: str) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name, text)
        return buffer.getvalue()

    make_artifact("art_sheet", "表格合并助手.zip", zip_bytes("README.md", "表格合并助手 1.0.0\n"), "p_lin")
    make_artifact("art_json", "json-formatter.md", "# JSON 格式化\n\n粘贴 JSON 后格式化。\n".encode(), "p_qi")
    make_artifact("art_excel", "excel-batch.py", b"# excel batch helper\nprint('hello')\n", "p_zhou")
    make_artifact("art_code", "code-review-skill.md", "# 代码审查助手\n".encode(), "p_lin")
    make_artifact("art_pdf", "pdf-toolbox.md", "# PDF 工具箱\n".encode(), "p_sun")
    make_artifact("art_log", "log-summary.py", b"# log summary\n", "p_qi")
    db.flush()

    # --- tools -----------------------------------------------------------
    def listed_tool(
        *,
        tool_id: str,
        version_id: str,
        kind: str,
        name: str,
        summary: str,
        instructions: str,
        tags: list[str],
        domain_id: str,
        creator: str,
        owner_dept: str,
        maintainer: str,
        audience_mode: str,
        selected: list[str],
        semver: str,
        change_note: str,
        source_type: str,
        artifact_id: str | None,
        https_url: str | None,
        manifest: dict,
        published_days_ago: int,
        icon_key: str,
    ) -> tuple[Tool, ToolVersion]:
        published = _at(published_days_ago)
        version = ToolVersion(
            id=version_id,
            tool_id=tool_id,
            semver=semver,
            change_note=change_note,
            source_type=source_type,
            artifact_id=artifact_id,
            https_url=https_url,
            manifest=manifest,
            state="APPROVED",
            audience_mode=audience_mode,
            audience_department_ids=selected,
            audience_revision=1,
            submitted_by_id=creator,
            submitted_at=published,
            published_at=published,
            kind=kind,
            name=name,
            summary=summary,
            instructions=instructions,
            domain_id=domain_id,
            tags=list(tags),
            icon_key=icon_key,
            revision=1,
            created_at=published,
            updated_at=published,
        )
        tool = Tool(
            id=tool_id,
            org_id=ORG_ID,
            kind=kind,
            name=name,
            summary=summary,
            instructions=instructions,
            domain_id=domain_id,
            tags=tags,
            icon_key=icon_key,
            creator_id=creator,
            origin_dept_id=owner_dept,
            owner_dept_id=owner_dept,
            maintainer_id=maintainer,
            status="LISTED",
            current_version_id=version_id,
            audience_mode=audience_mode,
            audience_department_ids=selected,
            first_listed_at=published,
            revision=1,
            created_at=published,
            updated_at=published,
        )
        db.add(version)
        db.add(tool)
        db.flush()
        db.add(
            OwnershipHistory(
                id=f"oh_{tool_id}",
                tool_id=tool_id,
                owner_dept_id=owner_dept,
                maintainer_id=maintainer,
                valid_from=published,
            )
        )
        score.award(
            db,
            tool=tool,
            reason="FIRST_LISTED",
            cause_id=f"first_listed:{tool_id}",
            occurred_at=published,
            rule_version=SCORE_RULE_V1["version"],
        )
        return tool, version

    t_sheet, v_sheet = listed_tool(
        tool_id="t_sheet",
        version_id="v_12",
        kind="UTILITY",
        name="表格合并助手",
        summary="合并巡检报表并按站点编号去重。",
        instructions="选择文件，核对表头后导出汇总表。",
        tags=["表格合并", "去重"],
        domain_id="domain_data",
        creator="p_lin",
        owner_dept=DEV,
        maintainer="p_lin",
        audience_mode="SELECTED",
        selected=[OPS],
        semver="1.0.0",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_sheet",
        https_url=None,
        manifest={"environment": "Windows 11", "data_access": "只读所选文件", "platform": "Windows", "entrypoint": "打开合并助手"},
        published_days_ago=20,
        icon_key="excel",
    )
    t_report, _v_report = listed_tool(
        tool_id="t_report",
        version_id="v_report",
        kind="SKILL",
        name="智能周报助手",
        summary="自动汇总工作记录，提炼关键成果与下周计划。",
        instructions="将一周的工作记录整理成列表，选择模板后生成周报。",
        tags=["周报生成", "办公提效"],
        domain_id="domain_office",
        creator="p_lin",
        owner_dept=DEV,
        maintainer="p_lin",
        audience_mode="OWNER_ONLY",
        selected=[],
        semver="2.4.1",
        change_note="首次发布",
        source_type="URL",
        artifact_id=None,
        https_url="https://example.org/weekly-report",
        manifest={"environment": "任意支持 SKILL 的助手", "data_access": "用户主动提供的记录", "client": "示例助手", "input_example": "一周工作记录", "output_example": "结构化周报"},
        published_days_ago=35,
        icon_key="magic",
    )
    t_json, _v_json = listed_tool(
        tool_id="t_json",
        version_id="v_json",
        kind="UTILITY",
        name="JSON 格式化",
        summary="支持 JSON 格式化、压缩、校验与差异对比。",
        instructions="粘贴 JSON，选择缩进方式后格式化。",
        tags=["开发调试", "数据处理"],
        domain_id="domain_dev",
        creator="p_qi",
        owner_dept=DEV,
        maintainer="p_qi",
        audience_mode="OWNER_TREE",
        selected=[],
        semver="3.0.2",
        change_note="修复嵌套对象定位",
        source_type="FILE",
        artifact_id="art_json",
        https_url=None,
        manifest={"environment": "Windows 11", "data_access": "仅本地文本", "platform": "Windows", "entrypoint": "运行时打开"},
        published_days_ago=30,
        icon_key="json",
    )
    t_excel, _v_excel = listed_tool(
        tool_id="t_excel",
        version_id="v_excel",
        kind="SCRIPT",
        name="Excel 批量处理",
        summary="批量合并、拆分和清洗 Excel 表格，自动去重。",
        instructions="准备列名相同的工作表副本，选择合并或按列拆分。",
        tags=["数据分析", "自动化"],
        domain_id="domain_data",
        creator="p_zhou",
        owner_dept=OPS,
        maintainer="p_zhou",
        audience_mode="OWNER_ONLY",
        selected=[],
        semver="1.8.0",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_excel",
        https_url=None,
        manifest={"environment": "Windows 10+", "data_access": "只读所选目录", "runtime": "Python 3.11", "dependencies": "openpyxl", "change_scope": "新增表头映射"},
        published_days_ago=25,
        icon_key="excel",
    )
    t_figma, _v_figma = listed_tool(
        tool_id="t_figma",
        version_id="v_figma",
        kind="MCP",
        name="网管拓扑 MCP",
        summary="连接综合网管，查询路由器、交换机端口状态与链路拓扑。",
        instructions="在 MCP 客户端中添加网管服务，通过部门授权连接设备视图。",
        tags=["网络拓扑", "故障定位"],
        domain_id="domain_design",
        creator="p_liang",
        owner_dept=DEV,
        maintainer="p_liang",
        audience_mode="ORG",
        selected=[],
        semver="1.5.0",
        change_note="支持样式变量读取",
        source_type="URL",
        artifact_id=None,
        https_url="https://example.org/figma-mcp",
        manifest={"environment": "任意 MCP 客户端", "data_access": "仅已授权设备视图", "transport": "Streamable HTTP", "authorization": "部门授权", "data_scope": "所选网络区域"},
        published_days_ago=40,
        icon_key="figma",
    )
    t_code, _v_code = listed_tool(
        tool_id="t_code",
        version_id="v_code",
        kind="SKILL",
        name="配置核查助手",
        summary="检查路由器配置变更，发现潜在问题并给出修复建议。",
        instructions="在助手中选中需要审查的配置片段，并说明变更目的。",
        tags=["配置审查", "网络运维"],
        domain_id="domain_dev",
        creator="p_lin",
        owner_dept=DEV,
        maintainer="p_lin",
        audience_mode="OWNER_ONLY",
        selected=[],
        semver="2.1.0",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_code",
        https_url=None,
        manifest={"environment": "任意支持 SKILL 的助手", "data_access": "用户选中的配置片段", "client": "示例助手", "input_example": "配置 diff", "output_example": "核查意见"},
        published_days_ago=10,
        icon_key="code",
    )
    t_pdf, _v_pdf = listed_tool(
        tool_id="t_pdf",
        version_id="v_pdf",
        kind="UTILITY",
        name="PDF 工具箱",
        summary="轻松完成 PDF 合并、拆分、压缩与文档转换。",
        instructions="选择本地 PDF，拖动调整页面顺序后导出。",
        tags=["PDF", "办公提效"],
        domain_id="domain_office",
        creator="p_sun",
        owner_dept=OPS,
        maintainer="p_sun",
        audience_mode="OWNER_ONLY",
        selected=[],
        semver="2.0.0",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_pdf",
        https_url=None,
        manifest={"environment": "Windows 11", "data_access": "仅本地文件", "platform": "Windows", "entrypoint": "双击打开"},
        published_days_ago=12,
        icon_key="pdf",
    )
    t_log, _v_log = listed_tool(
        tool_id="t_log",
        version_id="v_log",
        kind="SCRIPT",
        name="日志整理脚本",
        summary="按服务和日期整理本地日志，提取异常摘要。",
        instructions="选择日志副本所在目录和时间段，先预览匹配的文件。",
        tags=["自动化", "开发调试"],
        domain_id="domain_dev",
        creator="p_qi",
        owner_dept=DEV,
        maintainer="p_qi",
        audience_mode="OWNER_ONLY",
        selected=[],
        semver="1.2.1",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_log",
        https_url=None,
        manifest={"environment": "Linux / Windows", "data_access": "只读日志副本", "runtime": "Python 3.11", "dependencies": "标准库", "change_scope": "新增错误级别筛选"},
        published_days_ago=8,
        icon_key="terminal",
    )

    # A pending release from 维护系统部 to 路由器维护部: approval scope is the root.
    pending_version = ToolVersion(
        id="v_pending",
        tool_id="t_pending",
        semver="1.0.0",
        change_note="首次发布",
        source_type="FILE",
        artifact_id="art_pdf",
        manifest={"environment": "Windows 11", "data_access": "只读所选文件", "platform": "Windows", "entrypoint": "打开报表推送"},
        state="PENDING",
        audience_mode="SELECTED",
        audience_department_ids=[DEV],
        audience_revision=1,
        submitted_by_id="p_sun",
        submitted_at=_at(1),
        kind="SCRIPT",
        name="报表自动推送",
        summary="定时整理业务指标并生成图表，自动发送到指定群。",
        instructions="选择已授权的数据源与消息接收范围，预览口径后保存。",
        domain_id="domain_ops",
        tags=["自动化", "数据分析"],
        icon_key="chart",
        revision=1,
        created_at=_at(3),
        updated_at=_at(1),
    )
    pending_tool = Tool(
        id="t_pending",
        org_id=ORG_ID,
        kind="SCRIPT",
        name="报表自动推送",
        summary="定时整理业务指标并生成图表，自动发送到指定群。",
        instructions="选择已授权的数据源与消息接收范围，预览口径后保存。",
        domain_id="domain_ops",
        tags=["自动化", "数据分析"],
        icon_key="chart",
        creator_id="p_sun",
        origin_dept_id=OPS,
        owner_dept_id=OPS,
        maintainer_id="p_sun",
        status="DRAFT",
        audience_mode="SELECTED",
        audience_department_ids=[DEV],
        revision=1,
        created_at=_at(3),
        updated_at=_at(1),
    )
    db.add(pending_version)
    db.add(pending_tool)
    db.flush()
    db.add(
        OwnershipHistory(
            id="oh_t_pending",
            tool_id="t_pending",
            owner_dept_id=OPS,
            maintainer_id="p_sun",
            valid_from=_at(3),
        )
    )
    db.add(
        Approval(
            id="ap_19",
            org_id=ORG_ID,
            subject_type="VERSION",
            tool_id="t_pending",
            version_id="v_pending",
            submitted_by_id="p_sun",
            scope_kind="ROOT",
            scope_id=ROOT,
            scope_label="全组织",
            state="OPEN",
            revision=1,
            created_at=_at(1),
            due_at=NOW + timedelta(days=2),
        )
    )

    # A returned draft so /me/drafts and the publish flow have data.
    returned = ToolVersion(
        id="v_code_next",
        tool_id="t_code",
        semver="2.2.0",
        change_note="补充数据访问声明",
        source_type="FILE",
        artifact_id="art_code",
        manifest={"environment": "任意支持 SKILL 的助手", "data_access": "", "client": "示例助手", "input_example": "变更 diff", "output_example": "审查意见"},
        state="RETURNED",
        audience_mode="OWNER_ONLY",
        audience_department_ids=[],
        audience_revision=1,
        submitted_by_id="p_lin",
        submitted_at=_at(4),
        returned_reason="请补充工具读取的文件范围。",
        kind="SKILL",
        name="配置核查助手",
        summary="检查路由器配置变更，发现潜在问题并给出修复建议。",
        instructions="在助手中选中需要审查的配置片段，并说明变更目的。",
        domain_id="domain_dev",
        tags=["配置审查", "网络运维"],
        icon_key="code",
        revision=2,
        created_at=_at(5),
        updated_at=_at(3),
    )
    db.add(returned)

    draft_tool = Tool(
        id="t_draft",
        org_id=ORG_ID,
        kind="UTILITY",
        name="站点数据清洗",
        summary="按站点编号清洗重复的巡检记录。",
        instructions="导入表格后选择站点编号列。",
        domain_id="domain_data",
        tags=["清洗"],
        icon_key="database",
        creator_id="p_lin",
        origin_dept_id=DEV,
        owner_dept_id=DEV,
        maintainer_id="p_lin",
        status="DRAFT",
        audience_mode="OWNER_ONLY",
        revision=1,
        created_at=_at(0, 5),
        updated_at=_at(0, 5),
    )
    draft_version = ToolVersion(
        id="v_draft",
        tool_id="t_draft",
        semver="0.1.0",
        change_note="",
        state="DRAFT",
        draft_step="source",
        audience_mode="OWNER_ONLY",
        kind="UTILITY",
        name="站点数据清洗",
        summary="按站点编号清洗重复的巡检记录。",
        instructions="导入表格后选择站点编号列。",
        domain_id="domain_data",
        tags=["清洗"],
        icon_key="database",
        revision=1,
        created_at=_at(0, 5),
        updated_at=_at(0, 5),
    )
    db.add(draft_tool)
    db.add(draft_version)
    db.flush()
    db.add(
        OwnershipHistory(
            id="oh_t_draft",
            tool_id="t_draft",
            owner_dept_id=DEV,
            maintainer_id="p_lin",
            valid_from=_at(0, 5),
        )
    )

    # --- usage facts -----------------------------------------------------
    def use(tool: Tool, person_id: str, at, execution_id: str, channel: str = "REST") -> None:
        membership = access.active_membership(db, person_id, at, ORG_ID)
        if membership is None:
            return
        provider_dept_id = score.owner_at(db, tool, at)
        consumer_dept_id = membership.department_id
        fact = UsageFact(
            org_id=ORG_ID,
            execution_id=execution_id,
            type="USE_SUCCEEDED",
            tool_id=tool.id,
            version_id=tool.current_version_id,
            person_id=person_id,
            channel=channel,
            occurred_at=at,
            provider_dept_id=provider_dept_id,
            consumer_dept_id=consumer_dept_id,
            provider_path_ids=metrics_scope.department_path(db, provider_dept_id),
            consumer_path_ids=metrics_scope.department_path(db, consumer_dept_id),
        )
        db.add(fact)
        db.flush()
        if not score.is_author_or_maintainer(db, tool, person_id, at):
            score.award(
                db,
                tool=tool,
                reason="FIRST_USE",
                cause_id=f"first_use:{tool.id}:{person_id}",
                occurred_at=at,
            )

    use(t_sheet, "p_zhou", _at(2), "run_sheet_01")
    use(t_sheet, "p_zhou", _at(1), "run_sheet_02")
    use(t_sheet, "p_sun", _at(3), "run_sheet_03")
    use(t_figma, "p_zhou", _at(5), "run_figma_01")
    use(t_figma, "p_sun", _at(4), "run_figma_02")
    use(t_figma, "p_chen", _at(2), "run_figma_03")
    use(t_figma, "p_lin", _at(1), "run_figma_04")
    use(t_json, "p_liang", _at(2), "run_json_01")
    use(t_json, "p_lin", _at(1), "run_json_02")
    use(t_report, "p_lin", _at(6), "run_report_01")

    # --- downloads -------------------------------------------------------
    def complete_download(tool: Tool, version: ToolVersion, person_id: str, at, suffix: str) -> None:
        membership = access.active_membership(db, person_id, at, ORG_ID)
        download = Download(
            id=f"dl_{suffix}",
            org_id=ORG_ID,
            tool_id=tool.id,
            version_id=version.id,
            artifact_id=version.artifact_id or "",
            person_id=person_id,
            status="COMPLETED",
            created_at=at,
            expires_at=at + timedelta(minutes=5),
            completed_at=at,
        )
        db.add(download)
        provider_dept_id = score.owner_at(db, tool, at)
        consumer_dept_id = membership.department_id if membership else None
        db.add(
            UsageFact(
                org_id=ORG_ID,
                execution_id=download.id,
                type="DOWNLOAD_COMPLETED",
                tool_id=tool.id,
                version_id=version.id,
                person_id=person_id,
                channel="WEB",
                occurred_at=at,
                provider_dept_id=provider_dept_id,
                consumer_dept_id=consumer_dept_id,
                provider_path_ids=metrics_scope.department_path(db, provider_dept_id),
                consumer_path_ids=metrics_scope.department_path(db, consumer_dept_id),
                source_ref=download.id,
            )
        )

    complete_download(t_sheet, v_sheet, "p_zhou", _at(2, 2), "seed_sheet_1")
    complete_download(t_sheet, v_sheet, "p_zhou", _at(1, 2), "seed_sheet_2")
    complete_download(t_sheet, v_sheet, "p_sun", _at(2, 4), "seed_sheet_3")

    # --- favorites -------------------------------------------------------
    def favorite(tool: Tool, person_id: str, at) -> None:
        db.add(
            Favorite(
                id=f"fav_{tool.id}_{person_id}",
                org_id=ORG_ID,
                tool_id=tool.id,
                person_id=person_id,
                active=True,
                saved_at=at,
                created_at=at,
                updated_at=at,
            )
        )
        db.flush()
        score.award(
            db,
            tool=tool,
            reason="FAVORITE",
            cause_id=f"favorite:{tool.id}:{person_id}",
            occurred_at=at,
        )

    favorite(t_sheet, "p_zhou", _at(2, 1))
    favorite(t_sheet, "p_sun", _at(1, 3))
    favorite(t_figma, "p_chen", _at(3, 2))

    # --- reviews ---------------------------------------------------------
    def review(tool: Tool, version: ToolVersion, person_id: str, rating: int, text: str, at, *, reaward: bool = True) -> None:
        row = Review(
            id=f"rv_{tool.id}_{person_id}",
            org_id=ORG_ID,
            tool_id=tool.id,
            person_id=person_id,
            version_id=version.id,
            score=rating,
            text=text,
            state="ACTIVE",
            revision=1,
            created_at=at,
            updated_at=at,
        )
        db.add(row)
        db.flush()
        db.add(
            ReviewRevision(
                id=f"rvh_{tool.id}_{person_id}_1",
                review_id=row.id,
                score=rating,
                text=text,
                state="ACTIVE",
                version_id=version.id,
                actor_id=person_id,
                created_at=at,
            )
        )
        if reaward and rating >= 4:
            score.award(
                db,
                tool=tool,
                reason="POSITIVE_REVIEW",
                cause_id=f"review:{tool.id}:{person_id}",
                occurred_at=at,
            )
        db.add(
            Notification(
                id=f"n_seed_{tool.id}_{person_id}",
                org_id=ORG_ID,
                person_id=tool.creator_id,
                type="review.received",
                text=f"{db.get(Person, person_id).display_name}评价了你的「{tool.name}」",
                target_type="tool",
                target_id=tool.id,
                created_at=at,
            )
        )

    review(t_sheet, v_sheet, "p_zhou", 5, "按订单编号去重后结果准确。", _at(1))
    figma_reviewers = [
        ("p_zhou", 5, "排查端口状态时很方便。"),
        ("p_sun", 4, "链路拓扑查询结果很准确。"),
        ("p_chen", 5, "故障定位时能快速找到设备。"),
        ("p_lin", 4, "查询设备视图很快。"),
        ("p_he", 5, "接入手册清晰。"),
    ]
    for person_id, rating, text in figma_reviewers:
        review(t_figma, _v_figma, person_id, rating, text, _at(3))
    review(t_json, _v_json, "p_lin", 4, "嵌套对象定位很准。", _at(2))

    # A second notification about an approved tool.
    db.add(
        Notification(
            id="n_seed_listed",
            org_id=ORG_ID,
            person_id="p_lin",
            type="version.approved",
            text="「表格合并助手」已通过审核",
            target_type="tool",
            target_id="t_sheet",
            created_at=_at(20),
            read_at=_at(19),
        )
    )

    # --- application -----------------------------------------------------
    db.add(
        Application(
            id="app_1",
            org_id=ORG_ID,
            owner_id="p_he",
            department_id=DEV,
            name="报表自动化",
            purpose="定时汇总指标并通过 REST 回传有效使用。",
            status="ACTIVE",
            api_key_hash=hash_token("eh_demo_app_key_1"),
            scopes=["tools.read", "tools.download", "usage.write"],
            created_at=NOW - timedelta(days=90),
        )
    )
    db.add(
        ApplicationGrant(
            id="ag_1",
            org_id=ORG_ID,
            app_id="app_1",
            scopes=["tools.read", "tools.download", "usage.write"],
            audience_mode="OWNER_TREE",
            audience_department_ids=[],
            delegation_mode="USER",
            status="ACTIVE",
            revision=1,
            created_at=NOW - timedelta(days=90),
        )
    )

    db.commit()
    return True


def ensure_seed(db: OrmSession, settings: Settings) -> None:
    seed_all(db, settings)
