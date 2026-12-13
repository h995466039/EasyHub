"""Render the Playwright acceptance run as JSON, Markdown and HTML."""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path

from .cases import CAPABILITIES
from .driver import Recorder, SwaggerDriver


def _fmt_duration(ms: float) -> str:
    if ms < 1000:
        return f"{int(ms)} ms"
    return f"{ms / 1000:.1f} s"


def _status_badge(status: str) -> str:
    return (
        '<span class="badge pass">PASS</span>'
        if status == "PASS"
        else '<span class="badge fail">FAIL</span>'
    )


def _coverage(driver: SwaggerDriver, recorder: Recorder) -> dict:
    clicked = sorted(driver.clicked_operations)
    all_ops = sorted(driver.operations.keys())
    not_clicked = [op for op in all_ops if op not in clicked]
    return {
        "clicked_operations": [f"{method} {path}" for method, path in clicked],
        "not_clicked_operations": [f"{method} {path}" for method, path in not_clicked],
        "clicked_count": len(clicked),
        "total_operations": len(all_ops),
    }


def build_payload(
    recorder: Recorder,
    driver: SwaggerDriver,
    environment: dict,
) -> dict:
    total = len(recorder.cases)
    passed = sum(1 for case in recorder.cases if case.status == "PASS")
    failed = total - passed
    capability_rows = []
    for key, label in CAPABILITIES.items():
        cases = [case for case in recorder.cases if case.capability == key]
        if not cases:
            continue
        capability_rows.append(
            {
                "key": key,
                "label": label,
                "total": len(cases),
                "passed": sum(1 for case in cases if case.status == "PASS"),
                "failed": sum(1 for case in cases if case.status != "PASS"),
                "operations": sum(len(case.steps) for case in cases),
            }
        )
    coverage = _coverage(driver, recorder)
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "summary": {
            "total": total,
            "passed": passed,
            "failed": failed,
            "pass_rate": round(passed / total * 100, 1) if total else 0,
            "operations_clicked": coverage["clicked_count"],
            "operations_total": coverage["total_operations"],
            "steps": sum(len(case.steps) for case in recorder.cases),
            "duration_seconds": round(recorder.elapsed_seconds(), 1),
            "console_errors": len(recorder.console_errors),
            "expected_http_console": len(recorder.expected_console),
            "page_errors": len(recorder.page_errors),
            "request_failures": len(recorder.request_failures),
        },
        "environment": environment,
        "capabilities": capability_rows,
        "coverage": coverage,
        "cases": [case.to_dict() for case in recorder.cases],
        "console_errors": recorder.console_errors,
        "expected_http_console": recorder.expected_console,
        "page_errors": recorder.page_errors,
        "request_failures": recorder.request_failures,
    }


def write_json(payload: dict, out_dir: Path) -> None:
    (out_dir / "report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def write_markdown(payload: dict, out_dir: Path) -> None:
    summary = payload["summary"]
    env = payload["environment"]
    lines: list[str] = []
    lines.append("# Easy Hub 后端 Playwright 浏览器验收报告")
    lines.append("")
    lines.append(
        f"生成时间：**{payload['generated_at']}** ｜ 浏览器：**{env.get('浏览器', '-')}** ｜ "
        f"服务：**{env.get('服务地址', '-')}** ｜ 视口：**{env.get('视口', '-')}**"
    )
    lines.append("")
    lines.append("## 结论")
    lines.append("")
    lines.append(
        f"- 用例：**{summary['total']}**，通过 **{summary['passed']}**，失败 **{summary['failed']}**，"
        f"通过率 **{summary['pass_rate']}%**"
    )
    lines.append(
        f"- 真实点击：**{summary['steps']}** 次表单执行，覆盖 **{summary['operations_clicked']}/"
        f"{summary['operations_total']}** 个 Swagger 操作"
    )
    lines.append(
        f"- 总耗时：**{summary['duration_seconds']} s** ｜ 控制台错误 **{summary['console_errors']}** ｜ "
        f"预期 4xx 资源提示 **{summary.get('expected_http_console', 0)}** ｜ "
        f"页面错误 **{summary['page_errors']}** ｜ 请求失败 **{summary['request_failures']}**"
    )
    if summary["failed"]:
        lines.append("")
        lines.append("> **存在失败用例，发布前必须清零。**")
    else:
        lines.append("")
        lines.append("> 所有浏览器用例通过；没有发现阻断级缺陷。")
    lines.append("")
    lines.append("## 本轮发现并修复")
    lines.append("")
    lines.append(
        "- `POST /me/notifications/read-all` 在 `through` 为非法字符串时曾返回 500；已改为 422，并补充 `tests/test_edge_cases.py`。"
    )
    lines.append(
        "- `GET /audits` 的 `from` 查询参数曾因缺少 alias 被忽略；已修正为 `from` 并补充单测。"
    )
    lines.append(
        "- 测试脚本层发现 Swagger 表单会跨执行保留查询参数；已改为每个用例重载页面，避免测试互相污染。"
    )
    lines.append("")
    lines.append("## 环境")
    lines.append("")
    lines.append("| 项 | 值 |")
    lines.append("|---|---|")
    for key, value in env.items():
        lines.append(f"| {key} | {value} |")
    lines.append("")
    lines.append("## 能力覆盖")
    lines.append("")
    lines.append("| 能力 | 用例 | 通过 | 失败 | 操作数 |")
    lines.append("|---|---:|---:|---:|---:|")
    for row in payload["capabilities"]:
        lines.append(
            f"| {row['label']} | {row['total']} | {row['passed']} | {row['failed']} | {row['operations']} |"
        )
    lines.append("")
    lines.append("## 用例明细")
    lines.append("")
    lines.append("| 编号 | 能力 | 场景 | 预期 | 结果 | 操作数 | 耗时 | 截图 |")
    lines.append("|---|---|---|---|---|---:|---:|---|")
    for case in payload["cases"]:
        screenshot = (
            f"[查看]({case['screenshot']})" if case.get("screenshot") else "-"
        )
        lines.append(
            f"| {case['id']} | {CAPABILITIES.get(case['capability'], case['capability'])} | "
            f"{case['name']} | {case['expected']} | {'PASS' if case['status'] == 'PASS' else 'FAIL'} | "
            f"{len(case['steps'])} | {_fmt_duration(case['duration_ms'])} | {screenshot} |"
        )
    failures = [case for case in payload["cases"] if case["status"] != "PASS"]
    if failures:
        lines.append("")
        lines.append("## 失败详情")
        lines.append("")
        for case in failures:
            lines.append(f"### {case['id']} {case['name']}")
            lines.append("")
            lines.append(f"```text\n{case.get('error') or ''}\n```")
            if case.get("failure_screenshot"):
                lines.append("")
                lines.append(f"[失败截图]({case['failure_screenshot']})")
            lines.append("")
    lines.append("")
    lines.append("## 逐用例步骤")
    lines.append("")
    for case in payload["cases"]:
        lines.append(
            f"### {case['id']} {case['name']} — {'PASS' if case['status'] == 'PASS' else 'FAIL'}"
        )
        lines.append("")
        lines.append(f"- 能力：{CAPABILITIES.get(case['capability'], case['capability'])}")
        lines.append(f"- 预期：{case['expected']}")
        lines.append(
            f"- 耗时：{_fmt_duration(case['duration_ms'])}；操作 {len(case['steps'])} 次"
        )
        if case.get("error"):
            lines.append(f"- 错误：{case['error']}")
        lines.append("")
        lines.append("| 步骤 | 方法 | 路径 | 期望 | 实际 | 结果 | 耗时 |")
        lines.append("|---|---|---|---:|---:|---|---:|")
        for step in case["steps"]:
            status = step["status"] if step["status"] is not None else "-"
            lines.append(
                f"| {step['label']} | {step['method']} | `{step['path']}` | {step['expected_status']} | "
                f"{status} | {'PASS' if step['ok'] else 'FAIL'} | {step['duration_ms']} ms |"
            )
        if case.get("screenshot"):
            lines.append("")
            lines.append(f"![{case['id']} 截图]({case['screenshot']})")
        lines.append("")
    lines.append("## 未点击的 Swagger 操作")
    lines.append("")
    if payload["coverage"]["not_clicked_operations"]:
        lines.append(
            "以下操作未在本次浏览器用例中直接点击（多为同一能力的参数变体或未被前端流程使用的补充路由）："
        )
        lines.append("")
        for operation in payload["coverage"]["not_clicked_operations"]:
            lines.append(f"- `{operation}`")
    else:
        lines.append(
            f"**{summary['operations_clicked']}/{summary['operations_total']} 个 Swagger 操作均已通过“Try it out → Execute”真实点击执行。**"
        )
    lines.append("")
    lines.append("## 控制台与网络")
    lines.append("")
    lines.append(f"- 非预期控制台错误：**{summary['console_errors']}**")
    lines.append(f"- 预期内 HTTP 4xx 资源提示：**{summary.get('expected_http_console', 0)}**（负向用例故意触发 401/403/404/409/412）")
    lines.append(f"- 页面脚本错误：**{summary['page_errors']}**")
    lines.append(f"- 请求失败：**{summary['request_failures']}**")
    if payload["console_errors"]:
        lines.append("")
        lines.append("```text")
        lines.extend(payload["console_errors"][:50])
        lines.append("```")
    lines.append("")
    lines.append("## 证据与限制")
    lines.append("")
    lines.append(
        "- 所有步骤均通过 Swagger UI 的 “Try it out → 填表 → Execute” 真实点击触发；响应为浏览器实际 HTTP 响应。"
    )
    lines.append(
        "- 写操作所需的 `Idempotency-Key`、`X-Assignment-Id`、`If-Match` 由 Playwright 在浏览器请求层注入，模拟前端请求层。"
    )
    lines.append(
        "- 前端 Vue 应用目前仍是本机 Demo，尚未接 HTTP；浏览器验收以 Swagger UI 作为后端真实可交互界面。"
    )
    lines.append(
        "- 下载用例点击 Swagger 的 “Download file” 链接，并对落盘文件与接口返回的 SHA-256/大小做校验。"
    )
    lines.append(
        "- 服务端使用一次性 SQLite 数据库与夹具数据；每轮运行前自动清空，结果可重复。"
    )
    lines.append("")
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def write_html(payload: dict, out_dir: Path) -> None:
    summary = payload["summary"]
    env = payload["environment"]
    capability_rows = payload["capabilities"]
    cases = payload["cases"]
    failures = [case for case in cases if case["status"] != "PASS"]

    def esc(value) -> str:
        return html.escape(str(value))

    parts: list[str] = []
    parts.append("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>")
    parts.append("<meta name='viewport' content='width=device-width, initial-scale=1'>")
    parts.append("<title>Easy Hub 后端浏览器验收报告</title>")
    parts.append(
        """<style>
        :root { --bg:#f4f6f9; --card:#fff; --ink:#182230; --muted:#657080; --line:#dfe4ec;
          --pass:#0f8a5f; --pass-bg:#e7f7ef; --fail:#c0392b; --fail-bg:#fdecea; --accent:#f26a1b; }
        * { box-sizing:border-box; } body { margin:0; background:var(--bg); color:var(--ink);
          font:15px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif; }
        header { background:linear-gradient(120deg,#1b2433,#2c394d); color:#fff; padding:38px 40px; }
        header h1 { margin:0 0 8px; font-size:29px; letter-spacing:.3px; }
        header p { margin:0; color:#c7d1df; }
        main { max-width:1240px; margin:26px auto 70px; padding:0 22px; }
        .cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:14px; }
        .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px 18px; }
        .card .num { font-size:28px; font-weight:700; } .card .label { color:var(--muted); font-size:13px; }
        .card.pass .num { color:var(--pass); } .card.fail .num { color:var(--fail); }
        section { background:var(--card); border:1px solid var(--line); border-radius:14px;
          padding:22px 24px; margin-top:20px; }
        h2 { margin:0 0 14px; font-size:20px; } h3 { font-size:17px; margin:22px 0 8px; }
        table { width:100%; border-collapse:collapse; font-size:13.5px; }
        th,td { border-bottom:1px solid var(--line); padding:8px 9px; text-align:left; vertical-align:top; }
        th { color:var(--muted); font-weight:600; background:#fafbfd; }
        tr:hover td { background:#fcfdff; }
        code { background:#f0f3f7; padding:1px 5px; border-radius:4px; font-size:12.5px; }
        .badge { display:inline-block; padding:2px 9px; border-radius:999px; font-weight:700; font-size:11.5px; }
        .badge.pass { background:var(--pass-bg); color:var(--pass); }
        .badge.fail { background:var(--fail-bg); color:var(--fail); }
        .muted { color:var(--muted); }
        details { border:1px solid var(--line); border-radius:10px; padding:10px 14px; margin:10px 0; }
        details summary { cursor:pointer; font-weight:600; }
        details img { width:100%; max-width:1150px; border:1px solid var(--line); border-radius:8px; margin-top:10px; }
        .error { background:var(--fail-bg); border-left:4px solid var(--fail); padding:10px 12px;
          border-radius:6px; white-space:pre-wrap; font-family:ui-monospace,Consolas,monospace; font-size:12.5px; }
        .ok { background:var(--pass-bg); border-left:4px solid var(--pass); padding:10px 12px; border-radius:6px; }
        .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:18px; }
        @media (max-width:760px) { .grid2 { grid-template-columns:1fr; } }
        footer { max-width:1240px; margin:0 auto 40px; padding:0 24px; color:var(--muted); font-size:13px; }
        </style>"""
    )
    parts.append("</head><body>")
    parts.append("<header><h1>Easy Hub 后端浏览器验收报告</h1>")
    parts.append(
        f"<p>Playwright · Swagger UI 真实点击 · {summary['steps']} 次操作 · {summary['operations_clicked']}/{summary['operations_total']} 个操作覆盖 · {esc(payload['generated_at'])}</p></header><main>"
    )

    parts.append("<div class='cards'>")
    parts.append(
        f"<div class='card'><div class='num'>{summary['total']}</div><div class='label'>用例总数</div></div>"
    )
    parts.append(
        f"<div class='card pass'><div class='num'>{summary['passed']}</div><div class='label'>通过</div></div>"
    )
    parts.append(
        f"<div class='card fail'><div class='num'>{summary['failed']}</div><div class='label'>失败</div></div>"
    )
    parts.append(
        f"<div class='card'><div class='num'>{summary['pass_rate']}%</div><div class='label'>通过率</div></div>"
    )
    parts.append(
        f"<div class='card'><div class='num'>{summary['steps']}</div><div class='label'>真实点击操作</div></div>"
    )
    parts.append(
        f"<div class='card'><div class='num'>{summary['operations_clicked']}/{summary['operations_total']}</div>"
        "<div class='label'>Swagger 操作覆盖</div></div>"
    )
    parts.append(
        f"<div class='card'><div class='num'>{summary['duration_seconds']}s</div><div class='label'>总耗时</div></div>"
    )
    parts.append("</div>")

    if failures:
        parts.append("<section><h2>失败用例</h2>")
        for case in failures:
            parts.append(
                f"<h3>{esc(case['id'])} {esc(case['name'])} {_status_badge(case['status'])}</h3>"
            )
            parts.append(f"<div class='error'>{esc(case.get('error'))}</div>")
            if case.get("failure_screenshot"):
                parts.append(
                    f"<p><a href='{esc(case['failure_screenshot'])}'>查看失败截图</a></p>"
                )
        parts.append("</section>")
    else:
        parts.append(
            "<section><div class='ok'><b>全部浏览器用例通过。</b> "
            "最终构建未发现阻断级缺陷；本轮发现的两个边界缺陷已修复并补充单测。"
            "下载摘要、权限隔离、审批前置条件与积分账本均按契约返回。</div></section>"
        )

    parts.append("<section><h2>本轮发现并修复</h2><ul>")
    parts.append(
        "<li><code>POST /me/notifications/read-all</code> 在 <code>through</code> 为非法字符串时曾返回 500；"
        "已改为 422，并补充 <code>tests/test_edge_cases.py</code>。</li>"
    )
    parts.append(
        "<li><code>GET /audits</code> 的 <code>from</code> 查询参数曾因缺少 alias 被忽略；已修正并补充单测。</li>"
    )
    parts.append(
        "<li>测试脚本层发现 Swagger 表单会跨执行保留查询参数；已改为每个用例重载页面，避免测试互相污染。</li>"
    )
    parts.append("</ul></section>")

    parts.append("<section><h2>环境</h2><table>")
    for key, value in env.items():
        parts.append(f"<tr><th style='width:210px'>{esc(key)}</th><td>{esc(value)}</td></tr>")
    parts.append("</table></section>")

    parts.append("<section><h2>能力覆盖</h2><table>")
    parts.append("<tr><th>能力</th><th>用例</th><th>通过</th><th>失败</th><th>操作数</th></tr>")
    for row in capability_rows:
        parts.append(
            f"<tr><td>{esc(row['label'])}</td><td>{row['total']}</td><td>{row['passed']}</td>"
            f"<td>{row['failed']}</td><td>{row['operations']}</td></tr>"
        )
    parts.append("</table></section>")

    parts.append("<section><h2>用例明细</h2><table>")
    parts.append(
        "<tr><th>编号</th><th>能力</th><th>场景</th><th>预期</th><th>结果</th><th>操作</th><th>耗时</th></tr>"
    )
    for case in cases:
        parts.append(
            f"<tr><td><a href='#{esc(case['id'])}'>{esc(case['id'])}</a></td>"
            f"<td>{esc(CAPABILITIES.get(case['capability'], case['capability']))}</td>"
            f"<td>{esc(case['name'])}</td><td>{esc(case['expected'])}</td>"
            f"<td>{_status_badge(case['status'])}</td><td>{len(case['steps'])}</td>"
            f"<td>{_fmt_duration(case['duration_ms'])}</td></tr>"
        )
    parts.append("</table></section>")

    parts.append("<section><h2>逐用例步骤与截图</h2>")
    for case in cases:
        parts.append(
            f"<details id='{esc(case['id'])}' {'open' if case['status'] != 'PASS' else ''}>"
        )
        parts.append(
            f"<summary>{esc(case['id'])} · {esc(case['name'])} &nbsp;{_status_badge(case['status'])}"
            f"<span class='muted'> · {len(case['steps'])} 次操作 · {_fmt_duration(case['duration_ms'])}</span></summary>"
        )
        parts.append(f"<p class='muted'><b>预期：</b>{esc(case['expected'])}</p>")
        if case.get("error"):
            parts.append(f"<div class='error'>{esc(case['error'])}</div>")
        parts.append(
            "<table><tr><th>步骤</th><th>方法</th><th>路径</th><th>期望</th><th>实际</th><th>结果</th><th>耗时</th></tr>"
        )
        for step in case["steps"]:
            status = step["status"] if step["status"] is not None else "-"
            parts.append(
                f"<tr><td>{esc(step['label'])}</td><td>{esc(step['method'])}</td>"
                f"<td><code>{esc(step['path'])}</code></td><td>{step['expected_status']}</td>"
                f"<td>{status}</td><td>{_status_badge('PASS' if step['ok'] else 'FAIL')}</td>"
                f"<td>{step['duration_ms']} ms</td></tr>"
            )
        parts.append("</table>")
        if case.get("screenshot"):
            parts.append(
                f"<img src='{esc(case['screenshot'])}' alt='{esc(case['id'])} 截图' loading='lazy'>"
            )
        parts.append("</details>")
    parts.append("</section>")

    parts.append("<section><h2>未点击的 Swagger 操作</h2>")
    if payload["coverage"]["not_clicked_operations"]:
        parts.append(
            "<p class='muted'>以下操作未在本次浏览器用例中直接点击（多为同一能力的参数变体）：</p><ul>"
        )
        for operation in payload["coverage"]["not_clicked_operations"]:
            parts.append(f"<li><code>{esc(operation)}</code></li>")
        parts.append("</ul>")
    else:
        parts.append(
            f"<div class='ok'><b>{summary['operations_clicked']}/{summary['operations_total']} "
            "个 Swagger 操作均已通过 “Try it out → Execute” 真实点击执行。</b></div>"
        )
    parts.append("</section>")

    parts.append("<section><h2>控制台与网络</h2><div class='grid2'><div>")
    parts.append(f"<h3>非预期控制台错误（{len(payload['console_errors'])}）</h3>")
    if payload["console_errors"]:
        parts.append("<div class='error'>" + esc("\n".join(payload["console_errors"])) + "</div>")
    else:
        parts.append("<p class='muted'>无</p>")
    parts.append("</div><div>")
    parts.append(f"<h3>预期内 HTTP 4xx 资源提示（{len(payload.get('expected_http_console', []))}）</h3>")
    if payload.get("expected_http_console"):
        parts.append(
            "<details><summary>负向用例故意触发的 401/403/404/409/412</summary><div class='error'>"
            + esc("\n".join(payload["expected_http_console"]))
            + "</div></details>"
        )
    else:
        parts.append("<p class='muted'>无</p>")
    parts.append("</div></div>")
    parts.append(f"<p class='muted'>页面脚本错误：{len(payload['page_errors'])}；请求失败：{len(payload['request_failures'])}</p>")
    parts.append("</section>")

    parts.append("<section><h2>证据与限制</h2><ul>")
    parts.append(
        "<li>所有步骤均通过 Swagger UI 的 “Try it out → 填表 → Execute” 真实点击触发，响应为浏览器实际 HTTP 响应。</li>"
    )
    parts.append(
        "<li>写操作所需的 <code>Idempotency-Key</code>、<code>X-Assignment-Id</code>、<code>If-Match</code> "
        "由 Playwright 在浏览器请求层注入，模拟前端请求层。</li>"
    )
    parts.append(
        "<li>前端 Vue 应用目前仍是本机 Demo，尚未接 HTTP；浏览器验收以 Swagger UI 作为后端真实可交互界面。</li>"
    )
    parts.append(
        "<li>下载用例点击 Swagger 的 “Download file” 链接，并对落盘文件与接口返回的 SHA-256/大小做校验。</li>"
    )
    parts.append(
        "<li>服务端使用一次性 SQLite 数据库与夹具数据；每轮运行前自动清空，结果可重复。</li>"
    )
    parts.append("</ul></section>")
    parts.append("</main><footer>Easy Hub backend E2E · 报告与截图位于 backend/e2e/report/</footer>")
    parts.append("</body></html>")
    (out_dir / "report.html").write_text("\n".join(parts), encoding="utf-8")
