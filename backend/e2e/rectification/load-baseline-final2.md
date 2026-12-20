# Easy Hub 负载测试（根规格 §10 基线）

- 时间：2026-12-21T01:31:37+08:00
- 服务：http://127.0.0.1:8032（uvicorn 4 workers，MySQL + Redis）
- 数据：{"users": 10021, "departments": 104, "tools": 10010, "usage_facts": 1000013}
- 并发：50，预热 5 轮后持续 600.4 s，会话 135
- 请求：54537，RPS 90.8，成功率 100.0%
- P50/P95/P99：521.7 / 843.1 / 1222.0 ms，最大 8414.0 ms
- 搜索 P95：819.4 ms（目标 ≤800 ms）；详情 P95：916.4 ms（目标 ≤800 ms）；工作台 P95：783.0 ms（目标 ≤2000 ms）
- 基线判定：未通过（enforce=True）

| 端点 | 请求 | 错误 | P50 | P95 | P99 |
|---|---:|---:|---:|---:|---:|
| department_dashboard | 5523 | 0 | 484.1 | 755.4 | 919.5 |
| me | 6313 | 0 | 497.6 | 773.8 | 940.0 |
| rankings | 1770 | 0 | 485.3 | 798.5 | 3072.3 |
| statistics | 7187 | 0 | 511.6 | 806.8 | 1083.7 |
| tool_detail | 12756 | 0 | 594.4 | 916.4 | 1108.6 |
| tools_list | 20988 | 0 | 508.7 | 819.4 | 2052.9 |

状态码：{"200": 54537}

## 基线检查

- [x] duration_at_least_600_seconds
- [x] concurrency_at_least_50
- [x] fixture_users_at_least_10000
- [x] fixture_departments_at_least_100
- [x] fixture_tools_at_least_10000
- [x] fixture_facts_at_least_1000000
- [ ] search_p95_within_800ms
- [ ] detail_p95_within_800ms
- [x] dashboard_p95_within_2000ms
- [x] success_rate_at_least_99_percent