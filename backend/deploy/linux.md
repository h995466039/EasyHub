# Easy Hub 测试环境（Debian 12）部署记录

> 这是**测试环境**记录。公司生产部署请先读 [../../PRODUCTION_DEPLOYMENT.md](../../PRODUCTION_DEPLOYMENT.md)，其中列出了 SSO、真实数据、必改代码/配置等生产准入项。

当前测试地址：`http://47.100.94.128/easyhub/`（页面登录：演示账号 + 访问码）。

> 这是**测试/演示部署**：HTTP + 页面演示登录（后端 dev-login + 访问码），不是生产认证方案。生产需要 HTTPS + 公司 SSO，并关闭 `EASYHUB_DEV_MODE` 和 `VITE_ALLOW_DEV_LOGIN`。

## 1. 组成

| 组件 | 位置/版本 |
|---|---|
| 前端 | `dist-deploy/index.html` → `/opt/easyhub/frontend/index.html` |
| 后端 | `/opt/easyhub/backend`，venv `/opt/easyhub/venv` |
| 进程 | systemd `easyhub-api.service`，127.0.0.1:8000，1 worker |
| 数据库 | MySQL 8.0.46，`easyhub` 库，用户 `easyhub@127.0.0.1` |
| 缓存 | Redis 7，`127.0.0.1:6379`，库 0 |
| 入口 | 现有 Nginx 80 端口，`/easyhub/` + `/easyhub/api/` |
| 认证 | 页面登录（演示账号 + `EASYHUB_DEMO_LOGIN_CODE` 访问码；后续替换公司 SSO） |

MySQL/Redis 都只监听 127.0.0.1；公网只开放 80/443，不暴露 3306/6379。

## 2. MySQL 8（低内存）

Debian 12 默认没有 MySQL，使用官方 APT 源：

```bash
gpg --keyserver hkps://keyserver.ubuntu.com --recv-keys B7B3B788A8D3785C
gpg --export B7B3B788A8D3785C > /usr/share/keyrings/mysql.gpg
echo 'deb [signed-by=/usr/share/keyrings/mysql.gpg] http://repo.mysql.com/apt/debian/ bookworm mysql-8.0' \
  > /etc/apt/sources.list.d/mysql.list
apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y mysql-server
```

1.6G 机器必须降内存，`/etc/mysql/conf.d/zz-easyhub-lowmem.cnf`：

```ini
[mysqld]
innodb_buffer_pool_size=16M
innodb_buffer_pool_instances=1
performance_schema=OFF
max_connections=50
key_buffer_size=4M
tmp_table_size=8M
max_heap_table_size=8M
innodb_log_buffer_size=4M
table_open_cache=100
sort_buffer_size=256K
read_buffer_size=256K
join_buffer_size=256K
skip-name-resolve
bind-address=127.0.0.1
```

创建库和用户（root 走 socket，不开放远程 root）：

```sql
CREATE DATABASE easyhub CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'easyhub'@'127.0.0.1' IDENTIFIED BY '<强密码>';
GRANT ALL PRIVILEGES ON easyhub.* TO 'easyhub'@'127.0.0.1';
FLUSH PRIVILEGES;
```

## 3. 后端

```bash
useradd --system --home /opt/easyhub --shell /usr/sbin/nologin easyhub
mkdir -p /opt/easyhub/{backend,frontend,storage} /etc/easyhub
# 上传/解压后端到 /opt/easyhub/backend
python3 -m venv /opt/easyhub/venv
/opt/easyhub/venv/bin/pip install -r /opt/easyhub/backend/requirements.txt
```

`/etc/easyhub/easyhub.env`（root:easyhub 0640）：

```dotenv
EASYHUB_ENV=development
EASYHUB_DEV_MODE=true
EASYHUB_COOKIE_SECURE=false
EASYHUB_AUTO_CREATE=false
EASYHUB_SEED_ON_START=false
EASYHUB_DB_URL=mysql+pymysql://easyhub:<强密码>@127.0.0.1:3306/easyhub?charset=utf8mb4
EASYHUB_DB_POOL_SIZE=10
EASYHUB_DB_MAX_OVERFLOW=10
EASYHUB_REDIS_URL=redis://127.0.0.1:6379/0
EASYHUB_CACHE_NAMESPACE=easyhub-deploy
EASYHUB_CACHE_TTL_SECONDS=30
EASYHUB_STORAGE_DIR=/opt/easyhub/storage
EASYHUB_CORS_ORIGINS=http://47.100.94.128
EASYHUB_RATE_LIMIT_ENABLED=true
EASYHUB_LOG_REQUESTS=true
EASYHUB_THREADPOOL_TOKENS=100
EASYHUB_DEMO_LOGIN_CODE=<访问码>
```

访问码只放在后端 env，不在前端 bundle；登录页输入后调用 `/auth/dev-login`。

迁移与基础夹具：

```bash
cd /opt/easyhub/backend
set -a; . /etc/easyhub/easyhub.env; set +a
/opt/easyhub/venv/bin/alembic upgrade head
/opt/easyhub/venv/bin/python - <<'PY'
from app.config import Settings
from app.database import init_db, make_engine, make_session_factory
from app.seed import seed_all
s = Settings.from_env(); e = make_engine(s); init_db(e)
db = make_session_factory(e)()
try: seed_all(db, s)
finally: db.close(); e.dispose()
PY
```

systemd 使用 [easyhub-api.service](./easyhub-api.service)：

```bash
cp easyhub-api.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now easyhub-api
curl -fsS http://127.0.0.1:8000/api/v1/ready
```

## 4. 前端

`.env.deploy`（页面演示登录）：

```dotenv
VITE_API_MODE=true
VITE_API_BASE_URL=/easyhub/api/v1
VITE_ALLOW_DEV_LOGIN=true
VITE_DEV_PERSON=p_lin
```

```bash
npm run build:deploy
# 上传 dist-deploy/index.html 到 /opt/easyhub/frontend/index.html
```

生产构建应设置 `VITE_ALLOW_DEV_LOGIN=false`，由 SSO 建立 `easyhub_session`；登录页会显示“请通过公司统一身份认证登录”。

## 5. Nginx 子路径

现有 80 端口 server block 中粘贴 [nginx-easyhub-subpath.conf](./nginx-easyhub-subpath.conf)，然后：

```bash
nginx -t && systemctl reload nginx
```

访问：

```text
http://47.100.94.128/easyhub/
```

Nginx 不再做 Basic Auth；页面登录由前端调用后端 `/auth/dev-login`（测试）。接入公司 SSO 后替换登录页与回调即可。

## 6. 验证

```bash
curl http://47.100.94.128/easyhub/api/v1/ready
# {"status":"ready","database":"ok","cache":"redis"}

curl -c /tmp/c -X POST \
  -H 'Content-Type: application/json' \
  -d '{"person_id":"p_lin","access_code":"<访问码>"}' \
  http://47.100.94.128/easyhub/api/v1/auth/dev-login
curl -b /tmp/c 'http://47.100.94.128/easyhub/api/v1/tools?limit=3'
```

浏览器已用 Playwright 验证：登录页 → 选择演示账号 → 集市真实卡片 → 详情 → 我的空间/评价 → 通知 → 退出登录，0 unexpected console/page error。

## 7. 容量告警

机器仅 2 vCPU / 1.6 GiB，且运行多个其他服务；部署后 load average 曾到 13-24、可用内存 ~50-170 MiB。MySQL 已降到 16M buffer pool，后端 1 worker；这只适合演示/轻量使用。200 并发压测是在清理数据前通过 SSH 隧道完成的（2484 请求/113 RPS/P95 3.64s），不能代表当前共享机器的生产容量。正式上线建议 4 vCPU/8 GiB 以上并独占实例。

## 8. 升级

```bash
systemctl stop easyhub-api
# 替换 /opt/easyhub/backend，安装依赖
cd /opt/easyhub/backend
set -a; . /etc/easyhub/easyhub.env; set +a
/opt/easyhub/venv/bin/alembic upgrade head
systemctl start easyhub-api
# 前端重新 build:deploy 并替换 index.html
```

