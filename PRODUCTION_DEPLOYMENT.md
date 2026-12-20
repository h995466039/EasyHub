# Easy Hub 生产部署说明（供公司内 AI / 运维执行）

> 适用版本：本仓库当前后端 + Vue 前端。
> 当前公网 `http://47.100.94.128/easyhub/` 是**测试/演示环境**（HTTP + 预置账号密码登录），不是本文的生产标准。生产必须使用 HTTPS、公司 SSO、真实组织数据，并关闭所有演示入口、轮换预置密码。
> 系统结构与数据模型见 [ARCHITECTURE.md](./ARCHITECTURE.md)。

---

## 0. 先读：生产准入红线

以下任一项未完成，**不要切生产流量**：

- [ ] 公司 SSO 已接入（当前代码只有本地账号密码 `/auth/login` 与 dev 登录，**没有真实 SSO 端点**）。
- [ ] HTTPS 证书就绪，HTTP 301 到 HTTPS。
- [ ] `EASYHUB_ENV=production`、`EASYHUB_DEV_MODE=false`、`EASYHUB_DEMO_LOGIN_CODE` 为空、`VITE_ALLOW_DEV_LOGIN=false`。
- [ ] `EASYHUB_AUTO_CREATE=false`、`EASYHUB_SEED_ON_START=false`，数据库已由 Alembic 迁移。
- [ ] MySQL/Redis 不对公网开放；应用与数据库之间走内网或 TLS。
- [ ] 已做数据库与附件备份恢复演练。
- [ ] 真实组织/人员/角色已从 HR 或组织系统导入；**没有执行 `seed_all` 的演示数据**。
- [ ] 生产验收清单（§12）全部通过。

> **给 AI 的硬规则**：涉及 `DROP DATABASE`、删用户、清附件、回滚迁移前，必须先备份并让人类确认；不要把数据库密码、SSO secret、证书私钥写进代码、日志或 issue；每一步执行后检查退出码和健康接口，失败就停，不要“猜着继续”。

---

## 0.1 一页版：公司部署前必须修改 / 确认什么

### A. 当前代码能力矩阵（先让业务/技术负责人确认）

| 能力 | 当前仓库状态 | 生产要求 | 不改能否上线 |
|---|---|---|---|
| 公司 SSO | **未实现**，只有本地账号密码 `/auth/login` + dev 登录 | 接 OIDC/CAS/统一网关头，映射员工，禁用 dev 登录 | **不能** |
| 页面登录 | 预置账号 + 初始密码（PBKDF2 哈希） | 替换为公司 SSO；轮换/停用预置账号 | **不能** |
| 工具集市/详情/收藏/评价/下载/我的空间/通知 | 前端 API 模式已接 | 保留，接真实数据 | 可以 |
| 排行榜 | 后端有接口，前端 API 模式**已接**（工具/贡献者/部门） | 接真实数据并验收 | 可以 |
| 驾驶舱 | 前端 API 模式**已接**（个人/创作者/部门/组织/运营/平台/应用） | 接真实数据并验收 | 可以 |
| 审核中心 | 前端 API 模式**已接**（列表/详情/通过/退回） | 接真实数据并验收 | 可以 |
| 系统管理（部门树/成员/新增子部门） | 前端 API 模式**已接** | 接真实组织数据并验收 | 可以 |
| 发布表单/草稿箱/退回重提 | 前端 API 模式**已接**（草稿/附件/预览/提交/退回续写） | 接真实数据并验收 | 可以 |
| 组织/人员/角色数据 | 只有演示 `seed_all`（部门树：数据通信维护部 → 路由器维护部/维护系统部/DCN园区维护部） | 从 HR/组织系统导入，禁止 demo seed | **不能** |
| 文件存储 | 本地磁盘 `EASYHUB_STORAGE_DIR` | 持久卷/对象存储 + 病毒扫描 | 视合规 |
| 限流 | 每 worker 进程内 | 网关或 Redis 全局限流 | 视规模 |
| 通知/统计投影 | 同步写，无 outbox | 高可靠需要 outbox/后台消费者 | 视 SLA |
| MySQL TLS | `database.py` 未内置 TLS 参数 | 内网私有链路或补 PyMySQL SSL | 视网络 |
| 可观测性 | 请求日志 + `/ready` | 接公司监控/日志平台 | 视运维 |
| 自动化测试 | 78 pytest / 21 前端 / Playwright 32 / 前端真实 E2E 12 用例 | 生产验收需另跑 §12 | 不能替代验收 |

> 结论：**当前代码是“可演示 + 可继续开发”的状态，不是开箱即用的生产 SSO 版本。** 公司 AI 如果只能做部署、不能改代码，最多部署为内网演示，不能对外生产。

### B. 必须修改的代码文件（按优先级）

| 优先级 | 文件/位置 | 当前 | 生产必须改成 | 验收 |
|---|---|---|---|---|
| P0 | `backend/app/routers/auth.py` | 预置账号 `/auth/login` + dev 登录 | 增加 `/auth/sso/login`、`/auth/sso/callback`；生产禁用 dev 登录 | 未登录 401/跳 SSO；SSO 用户可进 |
| P0 | `backend/app/config.py` | `dev_mode`、`demo_login_code` | 增加 SSO issuer/client/secret/redirect；生产校验禁止 dev | `Settings.validate()` 通过且 dev 不可用 |
| P0 | `backend/app/security.py`、`deps.py` | Cookie 会话由账号密码/dev 登录创建 | SSO 回调复用 `create_session`；或可信网关头解析 | 会话、登出、停用用户拒绝 |
| P0 | `src/ApiLogin.vue` | 预置账号 + 密码 | 改为“公司 SSO 登录”按钮/跳转 | 生产 bundle 无预置账号提示 |
| P0 | `src/api/client.ts` | `VITE_ALLOW_DEV_LOGIN` 控制 dev 登录 | 生产 `VITE_ALLOW_DEV_LOGIN=false`，SSO 由后端跳转 | 页面无匿名入口 |
| P1 | `backend/app/database.py` | MySQL 连接无 TLS 参数 | 若 DB 跨网/云，增加 PyMySQL `ssl` 配置 | TLS 连接验证 |
| P1 | `backend/app/limits.py` | 进程内限流 | 网关限流或 Redis 全局限流 | 多 worker 下限流一致 |
| P1 | `backend/app/routers/downloads.py` + storage | 本地文件 | 对象存储/扫描适配器 | 下载审计 + 扫描状态 |
| P1 | `backend/app/services/notify.py` | 同步通知 | outbox + 可重试消费者 | 失败可重试、不丢通知 |
| 已完成 | `src/ApiDashboard.vue`、`Rankings.vue`、`OrgAdmin.vue`、`Approvals.vue`、`Publish.vue` | API 模式页面 | 对接真实数据并验收 | 真实数据 |
| P2 | `backend/app/routers/mcp.py` | 浏览器会话鉴权 | 应用密钥/委托用户 | 生产 MCP 鉴权 |

> 只做 P0 也可以先上线“集市 + 详情 + 我的空间”，但必须把驾驶舱/审核/发布从导航隐藏，并让业务书面确认范围。当前 API 模式已隐藏这些页面。

### C. 必须修改的配置（测试 → 生产）

| 变量 | 测试环境常见值 | 生产必须 |
|---|---|---|
| `EASYHUB_ENV` | `development` | `production` |
| `EASYHUB_DEV_MODE` | `true` | `false` |
| `EASYHUB_DEMO_LOGIN_CODE` | 有访问码 | **空**（访问码登录只用于测试） |
| `EASYHUB_COOKIE_SECURE` | `false` | `true` |
| `EASYHUB_AUTO_CREATE` | `false/true` | `false` |
| `EASYHUB_SEED_ON_START` | `false` | `false` |
| `EASYHUB_DB_URL` | SQLite 或测试 MySQL | 生产 MySQL，最小权限账号 |
| `EASYHUB_REDIS_URL` | 可能无密码 | 带密码/TLS 的内网 Redis |
| `EASYHUB_CORS_ORIGINS` | 测试 IP | 生产 HTTPS 域名，非 `*` |
| `VITE_ALLOW_DEV_LOGIN` | `true` | `false` |
| `VITE_API_BASE_URL` | `/easyhub/api/v1` 或 `/api/v1` | 与实际 Nginx 路径一致 |
| Nginx auth | 测试无 Basic Auth | 公司 SSO 网关；不要把 `/api` 匿名暴露 |

### D. 测试环境绝对不要带到生产

- [ ] 不要复制 `47.100.94.128:/opt/easyhub` 到生产；重新构建、重新迁移。
- [ ] 不要复制测试 `.env`、访问码、`easyhub` 测试库、压测数据。
- [ ] 不要使用测试 root/MySQL/Redis/SSH 凭据；全部轮换。
- [ ] 不要保留 `EASYHUB_DEV_MODE=true`、`EASYHUB_DEMO_LOGIN_CODE`、`VITE_ALLOW_DEV_LOGIN=true`。
- [ ] 不要保留演示账号/演示工具/演示截图作为生产数据。
- [ ] 不要把 Nginx 配置里的测试子路径、测试证书、临时 Basic Auth 文件复制过去。

### E. 最小可上线路径（业务接受“先上集市”时）

1. 在预生产完成 P0 SSO（§9），用公司测试账号验收。
2. 准备生产 MySQL/Redis/域名/证书；轮换所有凭据。
3. 新库执行 Alembic；导入真实组织/人员/角色；**不执行 seed_all**。
4. 构建生产前端：`VITE_ALLOW_DEV_LOGIN=false`、`VITE_API_BASE_URL=/api/v1`；Nginx 根路径 + TLS。
5. 关闭 dev 登录和访问码；Nginx 前置公司 SSO；只暴露 443。
6. 跑 §12 功能/权限/数据/性能验收。
7. 配好监控与备份，做一次恢复演练。
8. 切流量；观察 30 分钟；保留回滚版本。

---

## 1. 目标架构

推荐 Linux（Debian 12 / Ubuntu 22.04+）：

```text
浏览器
  │ HTTPS 443（公司证书，HSTS）
  ▼
Nginx / 公司统一网关
  │ 反向代理 127.0.0.1:8000
  ▼
uvicorn 4 workers（systemd）
  │ 内网 3306                 │ 内网 6379
  ▼                           ▼
MySQL 8（主从/云 RDS）      Redis 7（带密码）
```

- 前端：Vite 构建的静态单文件，Nginx 托管。
- 后端：FastAPI + SQLAlchemy + Alembic。
- 缓存：Redis 共享 L2；不可用时降级进程内缓存。
- 文件：当前是本地磁盘（`EASYHUB_STORAGE_DIR`）；生产建议挂持久卷，对象存储需要二次开发。
- 不建议 Windows 作为生产 API 主机；Windows 原生方案见 `backend/deploy/README.md`，仅适合没有 Linux 的场景。

### 推荐规格

| 规模 | 建议 |
|---|---|
| 试点 / ≤300 人 | 4 vCPU / 8 GiB，MySQL 与应用同内网 |
| 根规格 §10 试点基线（1 万人员、100 部门、1 万工具、100 万事件、50 并发读取） | 8 vCPU / 16 GiB 应用，MySQL 独立 4 vCPU/8 GiB，Redis 2 GiB；以预热 10 分钟实测为准 |
| 多部门/多组织 | 应用水平扩展 + MySQL 主从/RDS + Redis 集群/哨兵 |

当前测试机 2 vCPU/1.6 GiB 只能演示，不能作为生产容量依据。

---

## 2. 需要业务/运维先提供的输入

让人类确认后再执行，AI 不要自行假设：

| 输入 | 示例 | 用途 |
|---|---|---|
| 生产域名 | `easyhub.corp.example.com` | Nginx server_name、CORS、Cookie |
| TLS 证书 | 公司 CA / cert+key | HTTPS |
| SSO 协议 | OIDC / OAuth2 / CAS / 网关头 | §9 |
| SSO client id/secret | 由 IdP 管理员发放 | 后端换 token |
| 员工唯一标识 | `employee_no` / email / 工号 | 映射 `persons` |
| MySQL 地址/库名 | `mysql.internal:3306/easyhub` | 应用连接 |
| MySQL 应用账号 | 最小权限，非 root | 迁移+运行 |
| Redis 地址/密码 | `redis.internal:6379/0` | 缓存 |
| 附件存储 | 本地持久卷路径 / 对象存储 | 下载 |
| 管理员首批名单 | 工号/域账号 | 初始化角色 |
| 监控/日志平台 | Prometheus/Loki/SLS | 可观测性 |

缺少 SSO 或真实组织数据时，最多做“预生产演示”，不能对外宣称生产。

---

## 3. 服务器预检（AI 第一步）

```bash
set -euo pipefail
cat /etc/os-release
uname -a
nproc
free -h
df -h /
python3 --version
node --version || true
command -v nginx || true
command -v mysql || true
command -v redis-cli || true
ss -ltnp | grep -E ':(80|443|3306|6379|8000) ' || true
```

验收：OS 受支持、磁盘 ≥20 GiB 可用、Python ≥3.11、Node ≥22（仅构建机）、80/443 可用。

建议创建专用账号与目录：

```bash
useradd --system --home /opt/easyhub --shell /usr/sbin/nologin easyhub
mkdir -p /opt/easyhub/{backend,frontend,storage} /etc/easyhub /var/log/easyhub
chown -R easyhub:easyhub /opt/easyhub
chmod 750 /opt/easyhub/storage
```

---

## 4. MySQL 8

### 4.1 如果公司已有 MySQL/RDS

跳过安装，向 DBA 申请：

```sql
CREATE DATABASE easyhub CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'easyhub_app'@'10.%' IDENTIFIED BY '<强密码>';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES
  ON easyhub.* TO 'easyhub_app'@'10.%';
```

- 生产建议迁移账号与运行账号分离：迁移账号有 DDL，运行账号只有 DML；当前代码默认同一账号，需按公司规范调整。
- 若走公网/云连接，必须启用 TLS，并在 `database.py` 的 `connect_args` 增加 PyMySQL `ssl` 配置；当前代码未内置 TLS 参数，不能直接假设可用。
- 字符集必须是 `utf8mb4`。

### 4.2 如果自建 MySQL 8（Linux）

Debian 12 官方源没有 MySQL 8，可用 MySQL APT 源（公司镜像源为准）：

```bash
# 以公司允许的方式安装 mysql-server 8.x；不要直接暴露 3306
# 安装后确认
mysql --protocol=socket -uroot -e "SELECT VERSION();"
```

低内存模板（仅小机器；生产按 DBA 建议）：

```ini
[mysqld]
innodb_buffer_pool_size=1G
max_connections=300
performance_schema=ON
bind-address=127.0.0.1
```

### 4.3 连通性验收

```bash
mysql -h <db-host> -u easyhub_app -p -e "SELECT 1" easyhub
```

失败先查：DNS、安全组、bind-address、`pg_hba` 类似权限、用户 host、TLS。

---

## 5. Redis 7

- 只对内网/本机监听；必须设置 `requirepass` 或 ACL；跨主机建议 TLS。
- 当前代码用 `redis.from_url`，支持 `redis://:<redis密码>@host:6379/0`；不支持自动降级到无密码（降级为内存缓存，但会丢共享失效语义）。
- 不要与其它业务共用 `FLUSHALL`；缓存 key 前缀由 `EASYHUB_CACHE_NAMESPACE` 隔离。

验收：

```bash
redis-cli -h <redis-host> -a '<redis密码>' ping   # PONG
```

`/api/v1/ready` 应返回 `"cache":"redis"`；如果是 `"memory"`，说明 Redis 未配置或启动时不可达。

---

## 6. 后端部署

### 6.1 构建/上传

在构建机（有 Node/Python）打后端包，**排除** `.env`、`var`、`.venv`、`__pycache__`、测试数据库：

```bash
tar -czf easyhub-backend.tar.gz \
  -C backend app migrations scripts requirements.txt alembic.ini
scp easyhub-backend.tar.gz <user>@<host>:/tmp/
```

目标机：

```bash
tar -xzf /tmp/easyhub-backend.tar.gz -C /opt/easyhub/backend
chown -R easyhub:easyhub /opt/easyhub/backend
python3 -m venv /opt/easyhub/venv
/opt/easyhub/venv/bin/pip install --upgrade pip
/opt/easyhub/venv/bin/pip install -r /opt/easyhub/backend/requirements.txt
```

### 6.2 生产环境文件

`/etc/easyhub/easyhub.env`，权限 `root:easyhub 0640`：

```dotenv
EASYHUB_ENV=production
EASYHUB_DEV_MODE=false
EASYHUB_DEMO_LOGIN_CODE=
EASYHUB_COOKIE_SECURE=true
EASYHUB_AUTO_CREATE=false
EASYHUB_SEED_ON_START=false

EASYHUB_DB_URL=mysql+pymysql://easyhub_app:<强密码>@<db-host>:3306/easyhub?charset=utf8mb4
EASYHUB_DB_POOL_SIZE=10
EASYHUB_DB_MAX_OVERFLOW=20
EASYHUB_DB_POOL_RECYCLE=1800

EASYHUB_REDIS_URL=redis://:<密码>@<redis-host>:6379/0
EASYHUB_REDIS_TIMEOUT=0.5
EASYHUB_CACHE_NAMESPACE=easyhub-prod
EASYHUB_CACHE_TTL_SECONDS=15
EASYHUB_CACHE_MAX_ENTRIES=500

EASYHUB_STORAGE_DIR=/opt/easyhub/storage
EASYHUB_CORS_ORIGINS=https://<生产域名>
EASYHUB_RATE_LIMIT_ENABLED=true
EASYHUB_RATE_LIMIT_LOGIN_PER_MINUTE=10
EASYHUB_RATE_LIMIT_READ_PER_MINUTE=1200
EASYHUB_RATE_LIMIT_WRITE_PER_MINUTE=240
EASYHUB_LOG_REQUESTS=true
EASYHUB_THREADPOOL_TOKENS=100
```

**自检**（必须通过，失败不要启动）：

```bash
cd /opt/easyhub/backend
set -a; . /etc/easyhub/easyhub.env; set +a
/opt/easyhub/venv/bin/python -c "from app.config import Settings; Settings.from_env().validate(); print('config ok')"
```

生产守卫会拒绝：SQLite、dev 模式、insecure cookie、自动建表/播种、wildcard CORS。`EASYHUB_DEMO_LOGIN_CODE` 留空，访问码登录只用于测试。

### 6.3 迁移

```bash
cd /opt/easyhub/backend
set -a; . /etc/easyhub/easyhub.env; set +a
/opt/easyhub/venv/bin/alembic upgrade head
```

- 迁移前必须备份；先在生产镜像/预生产库演练。
- 禁止在生产运行 `seed_all`；演示数据只用于测试。

### 6.4 systemd

`/etc/systemd/system/easyhub-api.service`（4 workers 按 CPU 调整）：

```ini
[Unit]
Description=Easy Hub API
After=network.target mysql.service redis-server.service
Wants=mysql.service redis-server.service

[Service]
Type=simple
User=easyhub
Group=easyhub
WorkingDirectory=/opt/easyhub/backend
EnvironmentFile=/etc/easyhub/easyhub.env
ExecStart=/opt/easyhub/venv/bin/uvicorn app.main:app \
  --host 127.0.0.1 --port 8000 --workers 4 \
  --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=5
LimitNOFILE=65535
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ReadWritePaths=/opt/easyhub/storage

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now easyhub-api
systemctl status easyhub-api --no-pager
curl -fsS http://127.0.0.1:8000/api/v1/ready
```

期望：`database: ok`、`cache: redis`。失败看 `journalctl -u easyhub-api -n 100`。

---

## 7. 前端构建与发布

### 7.1 生产构建（根路径，推荐）

构建机：

```bash
cd <repo>
npm ci
# .env.api 已设置 VITE_API_BASE_URL=/api/v1、VITE_ALLOW_DEV_LOGIN=false
npm run build:api
# 产物：dist-api/index.html
```

上传：

```bash
scp dist-api/index.html <user>@<host>:/opt/easyhub/frontend/index.html
```

### 7.2 子路径构建（例如 `/easyhub/`）

如果生产也挂在子路径，使用：

```bash
# .env.deploy 设置 VITE_API_BASE_URL=/easyhub/api/v1
# 生产必须设置 VITE_ALLOW_DEV_LOGIN=false
npm run build:deploy
scp dist-deploy/index.html <user>@<host>:/opt/easyhub/frontend/index.html
```

> 当前测试环境是子路径 + 演示登录；生产请改成根路径或子路径 + SSO，不要复用测试的 `VITE_ALLOW_DEV_LOGIN=true`。

### 7.3 静态文件权限

```bash
chown -R root:www-data /opt/easyhub/frontend
chmod -R 0644 /opt/easyhub/frontend/index.html
```

---

## 8. Nginx / TLS

必须：

- 80 → 301 到 443；HSTS；
- 只代理 `127.0.0.1:8000`；
- `client_max_body_size` 与后端 `EASYHUB_MAX_UPLOAD_BYTES` 对齐（默认 10 MB，建议 Nginx 12m）；
- 透传 `Host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`；
- 不要自行注入 `X-Dev-Person`；
- 如果 SSO 网关注入身份头，必须由网关覆盖并剥掉客户端同名头。

示例：

```nginx
server {
    listen 80;
    server_name easyhub.corp.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name easyhub.corp.example.com;

    ssl_certificate     /etc/nginx/certs/easyhub.crt;
    ssl_certificate_key /etc/nginx/certs/easyhub.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;

    client_max_body_size 12m;
    proxy_read_timeout 60s;

    location / {
        root /opt/easyhub/frontend;
        try_files $uri /index.html;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000/api/;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

`nginx -t && systemctl reload nginx` 后再做验收。

---

## 9. SSO 接入（当前代码尚未实现，必须补）

当前只有：

- `POST /api/v1/auth/dev-login`（演示，生产必须关）；
- `POST /api/v1/auth/logout`；
- Cookie `easyhub_session`（HttpOnly、SameSite=lax、生产 Secure）；
- `get_current_person` 依赖。

公司 AI 需要在预生产完成以下**二选一**：

### 方案 A：后端 OIDC/CAS 回调（推荐）

1. 新增 env：`SSO_ISSUER`、`SSO_CLIENT_ID`、`SSO_CLIENT_SECRET`、`SSO_REDIRECT_URI`。
2. 新增 `GET /api/v1/auth/sso/login`：生成 state/nonce，302 到 IdP。
3. 新增 `GET /api/v1/auth/sso/callback`：校验 state，用 code 换 token，取 `employee_no`/email。
4. 在 `persons` 中按公司唯一标识查人；无此人或已停用 → 403，不自动建账号。
5. 调用现有 `create_session(db, person.id, settings)`，设置 `easyhub_session`，302 回前端。
6. 前端登录页把“演示账号”替换成“公司 SSO 登录”按钮；生产构建 `VITE_ALLOW_DEV_LOGIN=false`。
7. 退出：清本地 Cookie；如有 SLO，再跳 IdP logout。

关键文件：

- `backend/app/routers/auth.py`（登录/回调/Cookie）
- `backend/app/security.py`（`create_session` / `resolve_session`）
- `backend/app/deps.py`（`get_current_person`）
- `src/ApiLogin.vue`、`src/api/client.ts`

### 方案 B：统一网关头

1. Nginx/auth gateway 完成 SSO；成功后注入 `X-Auth-Employee-No`。
2. Nginx 必须先 `proxy_set_header X-Auth-Employee-No "";`，再设网关值，禁止客户端伪造。
3. 后端新增 `TRUSTED_PROXY_CIDRS` 配置；仅当 `request.client.host` 属于可信代理时读取该头。
4. `get_current_person` 在无 Cookie 时用头查 `persons`，可创建会话或每请求解析。
5. 生产禁用 `dev-login`。

### SSO 验收

- 未登录访问 `/api/v1/me` → 401/跳 SSO；
- SSO 用户第一次访问自动映射到正确 `persons`；
- 离职/停用用户被拒绝；
- 普通员工无法伪造管理员头；
- 退出后会话失效；
- 审计能记录登录来源。

> 未完成 SSO 前，生产不能开放；测试环境的“访问码 + 演示账号”只能内网演示。

---

## 10. 生产数据初始化

**不要运行 `seed_all`，不要复制测试库。**

需要从 HR/组织系统导入：

| 表 | 用途 |
|---|---|
| `organizations` | 组织、时区 |
| `departments` | 部门树、编码 |
| `persons` | 员工、状态、工号/SSO 标识 |
| `memberships` | 主属/兼任、有效期 |
| `roles` | 角色、`permission_keys` |
| `assignments` | 人员-角色-范围 |
| `domains` | 业务领域 |

建议：

1. 由公司 AI 编写一次性导入脚本，先导入到预生产；
2. 校验人数、部门树、主属唯一、管理员 assignments；
3. 生产执行前备份，导入后跑 §12 权限抽查；
4. 初始管理员至少一个 `ROOT` 范围 + 可管理角色/组织/审计的 assignment。

`seed.py` 只可作字段参考；不要复制其中的演示人员、密码或 ID。

---

## 11. 备份、监控、日志

### 备份

```bash
# MySQL
mysqldump --single-transaction --routines --events \
  -h <db-host> -u <backup-user> -p easyhub > /backup/easyhub-$(date +%F-%H%M).sql

# 附件
tar -czf /backup/easyhub-storage-$(date +%F).tar.gz -C /opt/easyhub storage
```

- 每日全备 + binlog（按 RPO）；
- 备份复制到另一台机器/对象存储；
- 每季度做恢复演练；备份不验证等于没有。

### 监控

- `/api/v1/ready` 每 30s（DB/Redis）。
- Nginx 5xx 率、P95、RPS。
- MySQL 连接数、慢查询、磁盘、主从延迟。
- Redis 内存、命中率、连接数。
- 磁盘剩余（附件/日志）。
- systemd 重启次数、OOM。

### 日志

- `journalctl -u easyhub-api`；
- Nginx access/error；
- 应用日志含 `request_id`，排查时用它串联；
- 不要把密码/token/Cookie 写入日志。

---

## 12. 生产验收清单

### 功能

- [ ] HTTPS 打开首页，HTTP 自动跳转。
- [ ] SSO 登录成功；未登录 API 401/跳转。
- [ ] 集市只显示当前用户有权访问的工具。
- [ ] 详情/版本/下载按任职和受众校验。
- [ ] 收藏、评价、撤销评价正常。
- [ ] 发布 → 审批 → 上架 → 归档全流程。
- [ ] 部门/人员/角色/审计按范围可见。
- [ ] 退出后 Cookie 失效。

### 权限

- [ ] 普通员工不能访问管理/他人草稿。
- [ ] 部长只能管理本部门范围（根部门部长按 ROOT 范围），不能越权到其它部门。
- [ ] 作者不能自审。
- [ ] 离职/停用人员无法登录和下载。

### 数据

- [ ] `alembic current` 与代码版本一致。
- [ ] 关键表行数与 HR 导入核对。
- [ ] 无演示账号/演示工具/访问码。

### 性能

- [ ] 按根规格 §10 固定数据准备 1 万人员、100 部门、1 万工具、100 万事件，预热后以 50 并发读取持续 10 分钟；搜索/详情 P95 ≤800ms、工作台 P95 ≤2s，并记录实测与偏差。
- [ ] 错误率 <0.1%，无 5xx。
- [ ] MySQL/Redis/CPU/内存无持续打满。
- [ ] 同版本数据库 + 附件清单备份与恢复演练通过：摘要、评分账本、事件去重与统计对账一致，重放不重复计分，已撤销授权不因恢复或回放恢复。

> 证据入口：`backend/scripts/seed_scale.py`（固定规模夹具）、`backend/scripts/load_test.py`（默认 50 并发、预热后 600 秒并核对 §10 阈值）、`backend/e2e/load_report.md`。本地或小规格结果不得替代生产容量签收。

---

## 13. 升级与回滚

### 升级

```bash
set -euo pipefail
systemctl stop easyhub-api
mysqldump ... > /backup/pre-deploy-$(date +%F-%H%M).sql
# 备份附件
tar -xzf easyhub-backend-<version>.tar.gz -C /opt/easyhub/backend
/opt/easyhub/venv/bin/pip install -r /opt/easyhub/backend/requirements.txt
set -a; . /etc/easyhub/easyhub.env; set +a
/opt/easyhub/venv/bin/alembic upgrade head
systemctl start easyhub-api
curl -fsS http://127.0.0.1:8000/api/v1/ready
# 替换前端 index.html
```

### 回滚

1. 停服务；
2. 恢复上一版代码 + 前端；
3. 若迁移不可逆，恢复数据库备份；**不要盲目 `alembic downgrade`**；
4. 启动并验收；
5. 记录事故与原因。

---

## 14. 常见故障

| 现象 | 排查 |
|---|---|
| `/ready` 503 | MySQL/Redis 地址、账号、TLS、防火墙、连接池 |
| 502/504 | uvicorn 未起、端口错、Nginx upstream 超时、机器 OOM |
| `cache: memory` | `EASYHUB_REDIS_URL` 未配置/Redis 不可达 |
| 登录 401 | SSO 未接、Cookie Secure/域名、反向代理未透传 |
| 上传 413 | Nginx `client_max_body_size`、`EASYHUB_MAX_UPLOAD_BYTES` |
| 登录循环 | Cookie Path/Domain/Secure、SameSite、HTTPS |
| 权限不对 | `memberships`/`assignments` 范围、部门树、审计日志 |
| 多 worker 限流不准 | 当前限流是进程内；需要网关/Redis 限流 |
| 内存高 | worker 数 × 线程/连接池；MySQL buffer pool；容器/主机限制 |

---

## 15. 给公司 AI 的执行顺序（照做）

1. 收集 §2 输入；缺 SSO/域名/证书就停，不要先上线。
2. 预检 §3；记录版本。
3. 准备 MySQL/Redis（§4/§5），只开内网，建最小权限账号。
4. 部署后端（§6），先不接流量。
5. 在预生产完成 SSO（§9），生产关闭 dev 登录。
6. 导入真实组织数据（§10）；禁止 demo seed。
7. 构建前端（§7），Nginx/TLS（§8）。
8. 跑 §12 验收与 §10 容量基线；失败回退。
9. 配监控/备份（§11）。
10. 切换流量；保留旧版本与数据库备份；观察 30 分钟。
11. 记录变更、版本、迁移 revision、备份路径。

### AI 停止条件

遇到以下情况立即停并请求人类确认：

- 要执行 `DROP`/`TRUNCATE`/删除生产文件；
- 要开放 3306/6379 到公网；
- SSO 未完成但被要求“先开”；
- 生产数据缺失/人数不对；
- 迁移报错或备份失败；
- 健康检查连续失败；
- 发现密钥进入代码/日志/聊天。

---

## 附录 A：当前测试环境与生产差异

| 项 | 测试环境 | 生产要求 |
|---|---|---|
| 地址 | `http://47.100.94.128/easyhub/` | `https://<公司域名>/` |
| 认证 | 演示账号 + 共享访问码 | 公司 SSO |
| 数据库 | 本机 MySQL 8，基础演示数据 | 内网 MySQL/RDS，真实组织数据 |
| 缓存 | 本机 Redis 无密码 | 内网 Redis + 密码 |
| 进程 | 1 worker | 4-8 workers |
| 机器 | 2 vCPU/1.6 GiB 共享 | 4-8 vCPU/8-16 GiB 独占 |
| 文件 | 本地磁盘 | 持久卷/对象存储 |
| 备份 | 未生产化 | 每日 + 异地 + 演练 |

## 附录 B：关键环境变量速查

```dotenv
EASYHUB_ENV=production
EASYHUB_DEV_MODE=false
EASYHUB_DEMO_LOGIN_CODE=
EASYHUB_COOKIE_SECURE=true
EASYHUB_AUTO_CREATE=false
EASYHUB_SEED_ON_START=false
EASYHUB_DB_URL=mysql+pymysql://user:pass@host:3306/easyhub?charset=utf8mb4
EASYHUB_REDIS_URL=redis://:pass@host:6379/0
EASYHUB_CACHE_NAMESPACE=easyhub-prod
EASYHUB_STORAGE_DIR=/opt/easyhub/storage
EASYHUB_CORS_ORIGINS=https://easyhub.corp.example.com
EASYHUB_LOG_REQUESTS=true
EASYHUB_THREADPOOL_TOKENS=100
EASYHUB_RATE_LIMIT_ENABLED=true
```

## 附录 C：相关文件

- 当前测试/演示部署：[backend/deploy/linux.md](backend/deploy/linux.md)
- Windows 原生备用方案：[backend/deploy/README.md](backend/deploy/README.md)
- Nginx 样例：[backend/deploy/nginx-easyhub-subpath.conf](backend/deploy/nginx-easyhub-subpath.conf)
- systemd 样例：[backend/deploy/easyhub-api.service](backend/deploy/easyhub-api.service)
- 200 并发报告：[backend/e2e/load_report.md](backend/e2e/load_report.md)
- 接口契约：[前端接口文档.md](前端接口文档.md)
- 业务规格：[spec.md](spec.md)

