# Easy Hub 原生 Windows 部署（MySQL + Redis，不使用容器）

目标：Windows Server 上以 **MySQL 8 + Redis + Python 3.12 + Uvicorn 多 worker** 运行，IIS/Nginx 终止 TLS，Windows 任务计划开机自启。

> 当前公网测试环境实际部署在 Debian 12（systemd + Nginx 子路径），步骤见 [linux.md](./linux.md)。本文是 Windows 原生部署方案。

```
浏览器 / 客户端
      │ HTTPS 443
      ▼
IIS ARR / Nginx（TLS、请求体上限、X-Request-Id）
      │ HTTP 127.0.0.1:8000
      ▼
uvicorn × 4 workers（Windows 任务计划）
      │ 3306                    │ 6379
      ▼                         ▼
MySQL 8（47.100.94.128）      Redis（47.100.94.128）
```

## 1. 前置条件

- Windows Server 2019/2022 x64；项目放本地磁盘（不要放网络共享，SYSTEM 任务读不到）。
- Python 3.12 x64，安装时加入 PATH。
- MySQL 8.x：可安装在 `47.100.94.128`，也可用公司现有实例。若 MySQL 只监听 `127.0.0.1`，请在目标机执行本脚本，或通过 SSH 隧道连接；不要直接把 3306 暴露到公网。
- Redis 5+：Windows 可用 Memurai（Redis 兼容服务），或公司内网 Redis。
- 管理员权限用于登记开机任务、配置防火墙和 IIS/Nginx。

```powershell
python --version
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" --version
Get-Service | Where-Object { $_.Name -like "MySQL*" -or $_.Name -like "Memurai*" }
```

## 2. 安装 Python 依赖

```powershell
cd F:\EasyHub\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 3. 配置环境文件

```powershell
Copy-Item .\deploy\easyhub.env.example .\deploy\easyhub.env
notepad .\deploy\easyhub.env
```

至少修改：

- `EASYHUB_DB_URL`：`mysql+pymysql://easyhub:<密码>@47.100.94.128:3306/easyhub?charset=utf8mb4`（若只监听本机，改为 `127.0.0.1` 并在目标机运行，或使用 SSH 隧道）。
- `EASYHUB_REDIS_URL`：`redis://47.100.94.128:6379/0`；不启用 Redis 时留空。生产 Redis 建议启用 requirepass 并限制内网访问。
- `EASYHUB_CORS_ORIGINS`：前端实际域名，逗号分隔。
- `EASYHUB_STORAGE_DIR`：附件目录。

限制 env 文件权限：

```powershell
$me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
icacls .\deploy\easyhub.env /inheritance:r /grant:r "${me}:(R,W)" "*S-1-5-18:(R)" "*S-1-5-32-544:(F)"
```

## 4. 初始化 MySQL 与迁移

在能连到 MySQL 的机器上执行（需要 root 或等价建库/建用户权限）：

```powershell
cd F:\EasyHub\backend
.\deploy\bootstrap-mysql.ps1 `
  -DbHost 47.100.94.128 -Port 3306 `
  -RootUser root -RootPassword "<root密码>" `
  -AppUser easyhub -AppPassword "<至少12位，仅字母数字._->" `
  -EnvFile "F:\EasyHub\backend\deploy\easyhub.env"
```

脚本会：

1. 创建 `easyhub` 数据库（`utf8mb4` / `utf8mb4_unicode_ci`）；
2. 创建/更新 `easyhub` 用户并授权；
3. 把 `EASYHUB_DB_URL` 写回 env；
4. 执行 `alembic upgrade head`。

如果 `root` 只允许本机登录，把脚本放到 MySQL 服务器执行，或让 DBA 先创建库和用户，再手动运行：

```powershell
$env:EASYHUB_DB_URL = "mysql+pymysql://easyhub:<密码>@47.100.94.128:3306/easyhub?charset=utf8mb4"
.\.venv\Scripts\python.exe -m alembic upgrade head
```

## 5. Redis 配置与检查

`EASYHUB_REDIS_URL` 不为空时，缓存使用 Redis 共享 L2 + 本地 L1；写操作通过 Redis `epoch` 让所有 worker 失效。Redis 不可用时自动降级为进程内缓存，接口仍可用。

```powershell
# 用 Python 客户端检查
.\.venv\Scripts\python.exe -c "import os,redis; print(redis.from_url(os.environ['EASYHUB_REDIS_URL']).ping())"
```

或访问 `/api/v1/ready`，返回 `"cache": "redis"` 表示已接 Redis；`"memory"` 表示未配置/降级。

## 6. 前台启动验证

```powershell
.\deploy\run-api.ps1 -EnvFile .\deploy\easyhub.env -Foreground
```

另开窗口：

```powershell
.\deploy\check-health.ps1 -BaseUrl http://127.0.0.1:8000
# 期望: OK .../api/v1/ready，且 cache 为 redis/memory
```

## 7. 注册开机任务

管理员 PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy\install-api-task.ps1 `
  -EnvFile "F:\EasyHub\backend\deploy\easyhub.env"
```

- 任务名 `EasyHubAPI`，SYSTEM，开机启动，失败每分钟重启。
- `run-api.ps1` 内部还会在 uvicorn 崩溃后 5 秒重启。

```powershell
Get-ScheduledTask -TaskName EasyHubAPI | Get-ScheduledTaskInfo
Get-Content .\var\logs\api-$(Get-Date -Format yyyyMMdd).log -Tail 50
```

卸载：`.\deploy\uninstall-api-task.ps1`。

## 8. 反向代理与 TLS

- Nginx：使用 `deploy\nginx-easyhub.conf`，改域名/证书路径，`nginx -t && nginx -s reload`。
- IIS：安装 ARR + URL Rewrite，启用 proxy，把 `deploy\iis-web.config` 放到站点根目录。
- Uvicorn 保持 `EASYHUB_HOST=127.0.0.1`；只对 443 开防火墙，不暴露 8000/3306/6379。

## 9. 备份与恢复

```powershell
# 手工备份
.\deploy\backup-mysql.ps1 -EnvFile .\deploy\easyhub.env -RetentionDays 14

# 每日 02:30，SYSTEM 运行
powershell -ExecutionPolicy Bypass -File .\deploy\install-backup-task.ps1 `
  -EnvFile "F:\EasyHub\backend\deploy\easyhub.env" `
  -BackupDir "F:\EasyHub\backend\var\backups" `
  -At "02:30" -RetentionDays 14
```

恢复前停 API：

```powershell
Stop-ScheduledTask -TaskName EasyHubAPI
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" --protocol=TCP `
  -h 47.100.94.128 -u easyhub -p easyhub < "F:\EasyHub\backend\var\backups\easyhub-YYYYMMDD-HHMMSS.sql"
Start-ScheduledTask -TaskName EasyHubAPI
```

备份文件要复制到另一台机器；本机备份不防磁盘损坏。

## 10. 升级

```powershell
cd F:\EasyHub\backend
Stop-ScheduledTask -TaskName EasyHubAPI
.\deploy\backup-mysql.ps1 -EnvFile .\deploy\easyhub.env
# 替换代码 / 安装依赖
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:EASYHUB_DB_URL = (Select-String -Path .\deploy\easyhub.env -Pattern '^EASYHUB_DB_URL=(.+)$').Matches.Groups[1].Value
.\.venv\Scripts\python.exe -m alembic upgrade head
Start-ScheduledTask -TaskName EasyHubAPI
.\deploy\check-health.ps1
```

## 11. 并发与 MySQL 调优

- 200+ 并发建议 MySQL 8 + 4-8 个 uvicorn worker，`EASYHUB_WORKERS=4` 起步。
- 连接预算 = workers × (`DB_POOL_SIZE + DB_MAX_OVERFLOW`)；4 × 30 = 120，MySQL `max_connections` 建议 300+。
- 关键参数：`innodb_buffer_pool_size`（物理内存 50%-70%）、`innodb_log_file_size`、`max_connections`、`wait_timeout`；由 DBA 审核。
- Redis 共享缓存已接入；**限流仍是每 worker 内存**，严格全局限流需网关或 Redis 限流。
- 不要用 SQLite 做生产；它只用于本地开发。

负载复跑：

```powershell
python scripts\seed_scale.py --db-url "mysql+pymysql://easyhub:<pwd>@47.100.94.128:3306/easyhub?charset=utf8mb4" --users 400 --tools 1000 --facts 100000
python scripts\load_test.py --db-url "mysql+pymysql://easyhub:<pwd>@47.100.94.128:3306/easyhub?charset=utf8mb4" --concurrency 200 --duration 30 --workers 4
```

## 12. 故障排查

| 现象 | 检查 |
|---|---|
| `/api/v1/ready` 503 | MySQL 服务/网络、`EASYHUB_DB_URL`、用户授权、`bind-address` |
| `cache: memory` | `EASYHUB_REDIS_URL` 未配置或 Redis 不可达；看日志 `redis unavailable` |
| 任务启动即退出 | `var\logs\api-*.log`、`.venv`、env 文件编码 |
| 登录 401 | 生产关闭 dev 登录后需公司 SSO 网关；本地联调才用 dev-login |
| 上传 413 | Nginx/IIS 请求体上限与 `EASYHUB_MAX_UPLOAD_BYTES` 是否一致 |
| 限流不准 | 当前为进程内限流；接 Redis/网关 |

## 13. 本机验证（无 MySQL 时）

- `bootstrap-mysql.ps1 -DryRun -RootPassword x -AppPassword 123456789012`：只打印 SQL/迁移步骤。
- `backup-mysql.ps1 -DryRun -EnvFile <含 MySQL URL 的 env>`：只打印备份路径。
- `install-api-task.ps1 -DryRun`、`install-backup-task.ps1 -DryRun`：只打印任务定义。
- `run-api.ps1 -Foreground` 可先用 SQLite env 验证进程；生产必须 MySQL。
- PowerShell 语法检查：

```powershell
Get-ChildItem .\deploy\*.ps1 | ForEach-Object {
  [System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$null, [ref]$null) | Out-Null
  "OK $($_.Name)"
}
```

