# PostgreSQL 部署、迁移与恢复

## 存储边界

运行时只使用 PostgreSQL。每个实例使用一个独立数据库和 `atlas` schema。47 张业务表覆盖账号、权限、会话、审计、资产、机器、集群、监控、日志、任务和通知。`metadata` 记录版本、租户、旧库迁移标记和数据卷标识。数据库与 `/data/.postgres` 必须配套。首次初始化和迁移通过事务锁互斥。缺少连接、卷不匹配、旧库尚未迁移时拒绝启动。

- Compose 执行 `./deploy.sh compose`。自带 PostgreSQL 16，不向宿主机映射数据库端口。新实例随机生成数据库密码，应用使用独立非超级用户。`atlas-pg` 保存数据库，`atlas-auth` 保存连接凭据，`atlas-data` 保存加密密钥、绑定标识、Worker 锁、Terraform 运行目录。不要执行 `docker compose down -v`。
- 原生进程通过环境变量 `ATLAS_DATABASE_URL` 指向专属空库，应用角色需要连接、创建 schema 以及维护其对象的权限。远程连接建议配置受信任的 CA 和 `sslmode=verify-full`。连接串由密钥管理系统注入。运行 `./run.sh` 前检查 `ATLAS_DATA` 指向本实例的密钥卷。
- Kubernetes YAML 和 Helm 使用外置 PostgreSQL。先在目标命名空间提供 Secret `atlas-postgres`，键为 `ATLAS_DATABASE_URL`。Helm 可指定 `databaseSecret`。仅五个后端进程读取该 Secret。网关、浏览器、VPC Worker 和机器采集端无需数据库口令。升级时保留 PVC 和数据库。已有旧卷必须先完成离线迁移。

## 连接池和任务调度

各后端进程使用 psycopg 连接池，空闲下限为 0，默认上限为每进程 12，可用 `ATLAS_POOL_SIZE` 调整。按 5 个进程预留最多 60 个连接，另保留初始化、运维和备份额度。根据连接等待和数据库负载调整。短事务按业务域使用 PostgreSQL 事务级咨询锁。任务状态、领取和通知依赖同一数据库的提交与回滚。云任务和告警投递使用 `FOR UPDATE SKIP LOCKED`。私网任务沿用租约和回执机制。外部调用在领取事务后执行。中断的真实云操作仍需核对云端状态，不会盲目重放。

当前没有独立 Redis 或消息代理。权限和状态读取直接使用数据库。出现持续重复读取且索引优化不足时，再对允许短暂过期的统计数据引入缓存。出现独立消费者、跨区域事件分发或经验证的队列积压时，可通过事务发件箱接入消息代理。Compose 默认使用两个共享同一卷的中心 Worker 进程，只有持锁进程可以执行。跨主机调度和数据库高可用需另行验证。

## Compose 旧版离线迁移

先保留旧版清单、程序镜像、凭据和原数据卷备份，核对连接、集群及租户。暂停定时任务并排空所有执行队列，暂停采集写入。使用新版代码和与旧版相同的 Compose 项目名。以下操作会短暂停服。

```sh
docker compose build gateway
docker compose up -d --wait postgres
docker compose stop gateway worker cluster operations cloud iam
docker compose run --rm --no-deps -T iam python -m services.migrate_postgres
docker compose run --rm --no-deps -T iam python -m services.migrate_postgres --commit
docker compose up -d --no-build --wait --wait-timeout 180
docker compose ps
curl -fsS http://127.0.0.1:9210/ready
```

第一次导入在校验后回滚。第二次提交前会重复全量验证。迁移工具只读访问旧数据文件，核查源库完整性、表名、列名和任务状态，逐表流式复制并比对记录数与逐行 SHA-256 的无序校验和。保留原始 ID、授权序列、审计顺序、二进制密文及旧编排默认值。校验后安装触发器，避免历史通知重复发送。已初始化目标会拒绝再次导入。若提交结果不确定，先核查数据库的 `atlas.metadata` 和卷标识，不要删除标识或自动重试。

原生和 Kubernetes 迁移需先停掉所有写入进程，在挂载原卷、配置同一租户与目标库的单次维护环境执行上述两个 Python 命令。原生进程的默认目录为 `var`，容器内为 `/data`。迁移后核对登录、授权、云连接解密、集群只读访问、历史及新写入，再恢复采集和任务。将旧库移至受限的回退目录。确认新系统没有新写入时，可停新版并使用旧镜像、旧清单和原数据副本回退。已有新写入时需先对账和制定恢复方案，旧库不会同步。

## 备份与恢复

使用受限加密存储，先排空任务，停止应用写入并保留 PostgreSQL 运行。以下示例要求目标目录尚不存在。自定义格式转储本身不提供加密。不要把备份提交到仓库。

```sh
set -eu
umask 077
mkdir -p private
mkdir private/pg-backup
docker compose stop gateway worker cluster operations cloud iam
docker compose exec -T postgres pg_dump -U postgres -Fc --no-owner --no-acl \
  --exclude-table-data=atlas.sessions --exclude-table-data=atlas.flows atlas >private/pg-backup/atlas.dump
docker compose exec -T postgres pg_restore --list <private/pg-backup/atlas.dump >/dev/null
docker compose cp iam:/data/. private/pg-backup/data
docker compose up -d --no-build --wait
```

恢复到隔离的新环境，先创建独立空库和应用角色。用该应用角色执行 `pg_restore --single-transaction --no-owner --no-acl -d atlas atlas.dump`，再恢复配套数据目录、文件所有权、租户、外置密钥与 S3 配置。Compose 可在目标环境先单独启动 postgres，以该实例生成的 atlas 角色连接恢复。禁止覆盖已运行的数据库。核对绑定标识、账号、授权、资产、审计、集群凭据解密以及网关就绪后再允许流量。会话和未完成登录流程不随备份恢复。定期做异机恢复演练。`scripts.snapshot` 仅供旧版数据归档。

## 测试

运行 `sh verify.sh` 会自动创建仅绑定本机回环地址的临时 PostgreSQL 16 容器，测试完成后停止。也可设置 `ATLAS_TEST_PG` 指向允许创建和删除临时数据库的专用测试服务器，供 pytest、DOM 测试和独立联调脚本使用。不得使用业务库或生产管理员凭据。
