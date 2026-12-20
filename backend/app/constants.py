"""Business constants shared by routers and services."""

from __future__ import annotations

KINDS = ("SKILL", "MCP", "UTILITY", "SCRIPT")

KIND_MANIFEST_FIELDS: dict[str, tuple[str, ...]] = {
    "SKILL": ("client", "input_example", "output_example"),
    "MCP": ("transport", "authorization", "data_scope"),
    "UTILITY": ("platform", "entrypoint"),
    "SCRIPT": ("runtime", "dependencies", "change_scope"),
}

KIND_MANIFEST_LABELS: dict[str, dict[str, str]] = {
    "SKILL": {"environment": "适用环境", "data_access": "数据访问", "client": "适配客户端", "input_example": "输入示例", "output_example": "输出示例"},
    "MCP": {"environment": "适用环境", "data_access": "数据访问", "transport": "连接方式", "authorization": "所需授权", "data_scope": "数据范围"},
    "UTILITY": {"environment": "适用环境", "data_access": "数据访问", "platform": "支持平台", "entrypoint": "使用入口"},
    "SCRIPT": {"environment": "适用环境", "data_access": "数据访问", "runtime": "运行环境", "dependencies": "依赖项", "change_scope": "变更范围"},
}

AUDIENCE_MODES = ("OWNER_ONLY", "OWNER_TREE", "SELECTED", "ORG")

# Template capability keys from spec §7. A view row is emitted only when the
# assignment grants the capability through its role.
TEMPLATE_CAPABILITY: dict[str, str | None] = {
    "personal": "self.read",
    "creator": "tool.stats.own",
    "department": "stats.department",
    "organization": "stats.organization",
    "operations": "ops.department",
    "platform": "ops.platform",
    "application": "app.metrics",
}

TEMPLATE_COMPONENTS: dict[str, tuple[str, ...]] = {
    "personal": ("recent", "favorites", "reviews", "todo", "contribution"),
    "creator": ("metrics", "trend", "tools", "reviews_received", "drafts"),
    "department": ("metrics", "trend", "domain_mix", "tools", "tasks", "compare"),
    "organization": ("metrics", "trend", "department_compare", "flow", "maintenance"),
    "operations": ("tasks", "overdue", "unassigned", "returned"),
    "platform": ("stats_delay", "queue", "service_status", "audit"),
    "application": ("metrics", "grants", "expiry"),
}

KNOWN_PERMISSIONS = (
    "self.read",
    "tools.read",
    "tools.create",
    "tools.download",
    "tools.archive",
    "tools.suspend",
    "tools.transfer",
    "reviews.write",
    "favorites.write",
    "tool.stats.own",
    "stats.department",
    "stats.organization",
    "stats.person",
    "stats.compare",
    "release.review",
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
    "ops.department",
    "ops.platform",
    "app.metrics",
    "app.manage",
    "rankings.read",
    "statistics.read",
    "usage.write",
)

APP_SCOPES = (
    "tools.read",
    "tools.download",
    "tools.open_link",
    "departments.read",
    "rankings.read",
    "statistics.read",
    "usage.write",
)

# Score rule v1 (spec §6.2). Values are configurable only by adding a new
# rule version; historical entries keep their own version.
SCORE_RULE_V1 = {
    "version": "v1",
    "effective_from": "2026-01-01",
    "items": [
        {
            "reason": "FIRST_LISTED",
            "label": "首次正式上架",
            "delta": 20,
            "dedupe": "每工具终身一次",
            "reversal": "归档退出实时榜，不改历史；复上架不再发分",
        },
        {
            "reason": "FIRST_USE",
            "label": "第一次有效使用",
            "delta": 1,
            "dedupe": "每工具、每名非作者且非维护人的员工终身一次",
            "reversal": "认定误报时冲销原账",
        },
        {
            "reason": "FAVORITE",
            "label": "有效收藏",
            "delta": 2,
            "dedupe": "从未收藏到已收藏，每人每工具一次",
            "reversal": "取消时对原入账归属冲销 2 分",
        },
        {
            "reason": "POSITIVE_REVIEW",
            "label": "有效好评",
            "delta": 3,
            "dedupe": "从非好评变为 4 或 5 星",
            "reversal": "降到 3 星及以下或撤销时冲销原 3 分",
        },
    ],
    "text": "浏览、下载、分享点击、版本发布和无人值守调用不加分。取消与降星按原账冲销，跨期扣分落在动作发生期间。",
}

METRIC_DEFINITIONS: dict[str, dict[str, str]] = {
    "effective_runs": {
        "label": "有效使用",
        "definition": "范围与期间内经核准来源确认的人工成功任务数量。",
        "source": "授权接入方回传的 USE_SUCCEEDED；网页浏览与下载不计入。",
        "deduplication": "按跨来源 execution_id 去重；重复回传保留一条事实。",
    },
    "active_users": {
        "label": "有效使用人数",
        "definition": "上述任务涉及的不同使用者数量；父部门按人员 ID 重新去重。",
        "source": "USE_SUCCEEDED 事实的使用者快照。",
        "deduplication": "按 person_id 去重；同一人跨子部门只计一次。",
    },
    "adopted_tools": {
        "label": "采用工具数",
        "definition": "消费方期间至少一次有效人工使用的不同工具数。",
        "source": "USE_SUCCEEDED 事实，按消费部门分组。",
        "deduplication": "按 tool_id 去重。",
    },
    "coverage": {
        "label": "应用覆盖率",
        "definition": "消费方有效使用人数 ÷ 期间同范围至少有一段有效在职主属的不同员工数。",
        "source": "USE_SUCCEEDED 与任职区间。",
        "deduplication": "分子分母都按 person_id 去重；使用必须发生在有效主属区间内。",
    },
    "cross_dept_rate": {
        "label": "跨部门复用率",
        "definition": "提供方被不同主属部门使用的有效任务次数 ÷ 该提供方全部有效任务次数。",
        "source": "USE_SUCCEEDED 事实的提供方/消费方快照。",
        "deduplication": "按事实 ID 去重，父子汇总重算分子分母。",
    },
    "review_count": {
        "label": "评价人数",
        "definition": "工具当前有效评分人数。",
        "source": "评价表当前有效状态。",
        "deduplication": "每人每工具一条有效评价。",
    },
    "rating_avg": {
        "label": "平均评分",
        "definition": "当前有效评分总和除以有效评分人数。",
        "source": "评价表当前有效状态。",
        "deduplication": "撤销不作 0 星；未舍入值参与排序。",
    },
    "contribution": {
        "label": "贡献积分",
        "definition": "期间积分账本差额之和。",
        "source": "积分账本。",
        "deduplication": "按账本记录去重；冲销以反向记录实现。",
    },
    "per_capita": {
        "label": "人均贡献",
        "definition": "期间贡献积分 ÷ 同范围期间在职去重人数。",
        "source": "积分账本与任职区间。",
        "deduplication": "人员按 person_id 去重。",
    },
    "downloads": {
        "label": "成功下载次数",
        "definition": "分发服务确认完成的下载会话数。",
        "source": "DOWNLOAD_COMPLETED 事实。",
        "deduplication": "同一分发会话重试或分段合并为一次。",
    },
    "downloaders": {
        "label": "下载人数",
        "definition": "有身份的独立下载人数。",
        "source": "DOWNLOAD_COMPLETED 事实。",
        "deduplication": "按 person_id 去重；纯系统下载单列。",
    },
    "link_opens": {
        "label": "外链访问次数",
        "definition": "明确打开外链资源的次数；访问不等于下载或成功任务。",
        "source": "LINK_OPEN 事实。",
        "deduplication": "按访问事件去重；不估计文件交付。",
    },
    "first_releases": {
        "label": "首次上架工具数",
        "definition": "期间首次上架的不同工具数，按首发时资产归属统计。",
        "source": "工具首发时间与归属历史。",
        "deduplication": "新版和重新上架不增加。",
    },
    "app_requests": {
        "label": "应用请求数",
        "definition": "核准应用期间通过 REST/MCP 发起的请求数。",
        "source": "应用请求日志。",
        "deduplication": "按请求 ID 去重。",
    },
    "success_rate": {
        "label": "成功率",
        "definition": "成功业务响应数 ÷ 应用请求数；MCP 业务错误不计成功。",
        "source": "应用请求日志。",
        "deduplication": "以业务结果而非传输状态判定。",
    },
    "p95_ms": {
        "label": "响应耗时 P95",
        "definition": "应用请求响应耗时的第 95 百分位，按升序第 ceil(0.95 × N) 个取值。",
        "source": "应用请求日志。",
        "deduplication": "按请求 ID 去重后计算。",
    },
    "stats_delay_minutes": {
        "label": "统计延迟",
        "definition": "最近一次统计投影与事实时间的延迟（分钟）。",
        "source": "统计投影消费者心跳与延迟指标。",
        "deduplication": "取最新采样点。",
    },
    "queue_depth": {
        "label": "待处理队列",
        "definition": "统计投影/通知/异常待处理队列长度。",
        "source": "队列与后台任务监控。",
        "deduplication": "取采样时点的队列长度。",
    },
    "service_status": {
        "label": "服务状态",
        "definition": "纳管服务的可用比例（1 表示全部可用）。",
        "source": "服务健康检查监控。",
        "deduplication": "取最近一次采样。",
    },
    "tracked_tools": {
        "label": "纳管工具",
        "definition": "当前组织范围内纳入平台登记的全部状态工具数。",
        "source": "工具登记表。",
        "deduplication": "按 tool_id 去重。",
    },
    "favorites": {
        "label": "有效收藏",
        "definition": "当前有效收藏状态数量。",
        "source": "收藏状态表。",
        "deduplication": "每人每工具一份有效状态。",
    },
    "reviews_given": {
        "label": "已发评价",
        "definition": "本人当前有效评价数量。",
        "source": "评价表当前有效状态。",
        "deduplication": "每人每工具一条有效评价。",
    },
    "active_days": {
        "label": "活跃天数",
        "definition": "期间内有有效人工使用事实的自然日数量（按组织时区）。",
        "source": "USE_SUCCEEDED 事实。",
        "deduplication": "按本地自然日去重。",
    },
}

UPLOAD_POLICY_REVISION = 1
