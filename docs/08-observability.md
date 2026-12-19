# 监控中心与采集端

[项目说明](../README.md) · [VPC Worker](06-workers.md) · [健康巡检](07-monitor.md) · [验收记录](../ACCEPTANCE.md)

## 主机采集

1. 新建服务器时选择中间件，或在已纳管主机详情申请首次安装。每个新选组件默认勾选「采集 CPU 和内存」及「采集容器日志尾部」。可按组件分别关闭。提交前在方案或审批表核对采集范围。
2. 需要在平台查看时，选择已升级的 VPC Worker。部署成功后，具备同一资产范围 view 和 monitor 权限的执行人会自动获得一项每 15 分钟的健康巡检。已有周期和手动暂停的设置保留。缺少授权时，由有权限的成员在「巡检与告警」开启健康检查。
3. 在「监控中心」选主机。查看采样时间、CPU、内存占容器限额的比例和最近日志。CPU 按核计，100% 对应一个逻辑核。页面按已收到的样本展示，点击刷新重新读取。没有新样本时检查时间戳和巡检回报。
4. 指标需 view，日志另需 logs。授权按资产完整范围匹配。停用健康巡检会停止回传，本机采集定时器仍独立运行。

### 采样与保留

五种目录中间件共用一套主机采集脚本和 systemd timer。安装脚本需 Ubuntu 或 Debian、systemd、Python 3 和 Docker。每分钟调用 docker stats 和 docker logs，只处理已选择的 Atlas 容器。主机原子替换 /etc/atlas/snapshot.json，私网节点在健康巡检时经 SSH 读取最新快照。启动脚本模式仅在主机保存快照。已完成初始化的主机不会因升级控制台自动重装采集端。

每次每个容器最多采集末尾 12 行，每行最多 240 个字符。过滤常见口令、令牌、Cookie 等关键词所在行，无法保证去除所有敏感内容。业务日志必须先在应用侧脱敏，敏感业务可关闭日志选项。中心保留 30 天指标与 7 天日志，默认明细窗口为 24 小时，页面每个组件最多展示 100 条去重日志。两个巡检周期之间的峰值或日志可能遗漏。完整日志归档和长期时序分析仍需专用后端。

排障时在目标主机执行以下命令，避免将快照发到公共渠道。

```sh
sudo systemctl status atlas-collect.timer
sudo journalctl -u atlas-collect.service -n 30
sudo stat /etc/atlas/snapshot.json
```

## Kubernetes 资源与应用性能

### 新建 EKS、ACK、GKE

管理员在「创建与纳管」选择集群产品，勾选「集群创建后安装 OpenTelemetry APM」。提交后从资源详情复制平台资产 ID。管理员需将正确的 kubeconfig 上下文和此 ID 绑定，项目、环境、云必须与资产一致。以下为示意配置。

```sh
ATLAS_CLUSTERS='{"lab":{"context":"lab-kubeconfig","cloud":"aws","project":"team","environment":"dev","asset":"替换为平台资产ID"}}'
```

按[部署手册](../deploy/README.md)更新集群服务配置并重启。一个资产只绑定一个上下文。管理员负责核对实际集群身份，系统不根据同名集群猜测目标。控制面可达且已成功应用后，集群服务约每 30 秒检查待执行记录，复核执行人和范围后提交安装。未提供绑定时保持等待。节点池尚未就绪时 Pod 可能处于 Pending。提交成功与 Pod 就绪分别核对。

### 已接入集群

管理员进入「监控中心」选择集群，点击「安装 / 检查采集端」并确认目标。失败后检查权限和同名资源，修复后可再次提交。仅更新带匹配管理标签的对象。安装使用独立名称空间 atlas-observe、单副本 Deployment 和 ClusterIP Service atlas-otel。部署权限涉及名称空间、Deployment 和 Service 的读取、创建与更新。读取指标需要服务代理权限，读取节点用量需要 Metrics API，备用视图需要节点列表权限。请将集群身份权限限制在所需范围。

采集器配置位于 services/observability.py，使用固定摘要的 OpenTelemetry Collector Contrib 0.139.0。安装不会修改业务 Deployment。业务应用需配置 OpenTelemetry SDK 或自动埋点代理，然后向集群内采集器发送 Trace。以支持以下环境变量的 SDK 为例。

```sh
OTEL_SERVICE_NAME=checkout
OTEL_TRACES_EXPORTER=otlp
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://atlas-otel.atlas-observe.svc:4318/v1/traces
```

也可使用 gRPC 4317。集群内服务同时提供 8889 指标端口。默认没有公网入口，集群内为明文 HTTP 且接收端未设置客户端鉴权。多租户环境应先落实网络策略、可信来源和传输加密。避免在服务名和 Span 名里包含用户标识或密钥。

### 如何解读

从集群总览选择「性能监控」，或在监控中心选择集群。后台轮询已接入集群，每轮结束后等待 60 秒。页面可选手动、30 秒或 60 秒刷新。节点选择影响节点趋势，命名空间选择影响 Pod 排行，应用性能按整个集群统计。页面关闭后仍会采样，集群多或响应慢时采样间隔会延长。

- CPU 以毫核、内存以 MiB 展示。悬停采样点查看数值。Kubelet 摘要包含相应字段时，另显示文件系统使用率及相邻样本的网络收发速率。计数器回退、间隔过长或样本不足时不计算速率。节点曲线每次至多包含 100 个节点。Pod 排行按最新数据计算，超过 1000 个有采样的 Pod 时先按 CPU 截取 1000 个。Pod 明细不写入历史。
- 「采集端可达」说明已读到指标端点。「等待业务上报」表示未发现可识别的业务 Span。检查应用是否完成插桩、服务名和导出端点是否生效，并在产生实际请求后检查应用导出日志。保留服务名 atlas-diagnostic-probe 供链路验证，诊断数据独立显示，禁止业务应用使用该名。

- 节点视图优先读取 Metrics API 的 CPU 和内存实时用量。接口不可用时，单节点集群尝试使用现有访问权限读取 Kubelet 节点摘要，展示 CPU 用量和内存工作集。未授权或多节点时显示可分配容量和 Ready 状态，无法读节点列表时显示空态。不会自动变更集群授权。
- APM 通过 spanmetrics 将 Trace 转换为按服务统计的 Span 数、错误数、错误率及平均耗时。一次请求可能产生多个 Span。计数随采集器重启重置，不活跃序列约 30 分钟过期。没有收到应用数据时不显示虚构的健康结论。
- 当前没有全量 Trace 留存、单次请求瀑布图、浏览器 SDK、自动改写业务容器或第三方 RAPM 产品安装。RAPM 在原项目中没有明确产品定义，资源视图与 APM 独立命名。

## 本地监控实测

在项目根目录执行。以下测试按需单独运行，独立 pytest 和 APM 检查须先设置 [ATLAS_TEST_PG](17-postgresql.md#测试)。使用本机 Docker Desktop、Python 3.12 虚拟环境、OpenSSL 和 kubectl。先准备与项目一致的 atlas-ops:0.1.0 镜像和 postgres:16 镜像。仅在可创建临时资源的本地环境执行。

```sh
sh scripts/live_sensor_docker.sh
.runtime/bin/python -m pytest -q -s tests/live_postgres.py
ATLAS_DATA=.check/obs-local .runtime/bin/python -m scripts.live_apm
```

- 机器脚本在关闭外部网络的临时容器中运行。临时证书仅挂载到该容器。保持正常上报间隔，约两分钟，需测试环境根分区实际使用率在 1% 至 100% 之间。检查三次指标、告警签名与恢复、文件增量采集和敏感行过滤。
- PostgreSQL 脚本创建名为 atlas-postgresql 的隔离容器，不发布端口。如果同名容器已存在，测试会退出。仅停止测试创建的容器。资产、身份和调度由临时测试库提供，中间件、SQL、Docker 采样及日志为真实数据。
- APM 脚本仅针对 docker-desktop，临时占用本机 24318 端口。在随机命名空间安装 OpenTelemetry 并发送单个测试 Span，结束后请求删除该命名空间。该测试使用本机已获授权的集群上下文，额外读取节点摘要作为对照。缺少 Metrics API 时应核对界面中的数据来源。只有标明实时用量的数据代表当前负载。

## 数据留存与回看

在监控中心选择机器或中间件，通过时间范围切换 24 小时明细、7 天趋势或 30 天趋势。后两种分别按 1 小时和 6 小时聚合，时间段从查询窗口起点滚动计算。蓝色显示均值，绿色显示峰值与均值之差。无样本的时段留空，不补零。展开数据表可以核对时段起点、均值和峰值。中间件 CPU 按单核 100% 计算，多核可超过 100%。

日志中心新增 3 天、7 天筛选。PostgreSQL 游标每次读取 256 条源记录，匹配满 200 行后保留同一采集时间的完整结果再翻页。查询按原有对象和日志权限校验。Operations 每分钟清理，每批最多 1000 条。中间件同一条记录里的日志先清空，指标到期再删除。升级无法恢复此前已清理的数据。以上保留期不改变 Pod 日志和集群快照规则。

| 入口 | PostgreSQL 表 | 留存和采集方式 |
| --- | --- | --- |
| 机器管理、监控中心 | PostgreSQL 的 machines、samples、incidents | 机器登记与策略持久保存，样本 30 天，已结束事件保留 90 天 |
| 日志中心 → 机器 | PostgreSQL 的 entries | 采集端增量上报，7 天 |
| 中间件监控与日志 | PostgreSQL 的 telemetry | Worker 回传的 CPU、内存保留 30 天，日志片段保留 7 天 |
| 巡检与告警 → 历史记录 | PostgreSQL 的 probe_history | 升级后每次完成的漂移或健康检查，按资源和检查类型最多 500 条、最长 30 天 |
| 集群管理 → 历史快照 | PostgreSQL 的 snapshots | 按列表访问留存数量、关注数、重启数及前 100 个对象名称与状态，不保存 YAML |
| 监控中心 → 采样记录 | PostgreSQL 的 snapshots | 按分钟记录节点、Pod 和服务总数、Span、错误及前 100 个节点和服务的指标。采集器重启可能使累计值归零 |
| 日志中心 → Kubernetes → 历史快照 | PostgreSQL 的 snapshots | 「采集并保存」按容器和行数重新读取，最多 2000 行、512 KiB，过滤常见凭据行后使用 cluster.key 加密。手动保存与上次实时读取的内容可能不同 |

集群快照保留 24 小时。每个账号、集群配置和授权范围内，每种资源在单个命名空间最多 48 份，全命名空间合计最多 500 份。Pod 日志相应上限为 10 份和 30 份。集群监控按集群配置隔离，管理员共享最近 200 份采样，最长 24 小时，非管理员无法读取。过期数据由服务定期清理。切换账号、权限或绑定后不会展示不匹配的快照。解除浏览器导入的集群会清除该别名的快照。日志过滤不能保证完全脱敏，敏感业务应避免手动保存。

Compose 使用 atlas-data 数据卷，Kubernetes 和 Helm 使用持久卷。保留数据卷才能跨容器重建恢复数据。备份请使用一致性数据库备份并妥善保存 cluster.key，避免删除卷或只备份镜像。当前为单副本应用，PostgreSQL 数据库需要单独备份。资源列表快照仅在访问时生成。集群性能采样独立运行，尚未写入 ClickHouse。

## 独立历史归档

| 对象 | PostgreSQL 默认窗口 | 可选 ClickHouse 窗口 |
| --- | --- | --- |
| Linux 机器与中间件指标 | 24 小时明细，7 天与 30 天趋势 | 90 天，按 24 小时汇总均值、峰值与样本数 |
| 机器与组件采样日志 | 最近 7 天 | 最近 30 天，按来源、组件、级别、关键词查询 |

从启用后收到的新采样开始归档，不自动补录旧库。监控中心选机器或组件后选择「90 天 · 归档」，日志中心选择「30 天 · 归档」。授权仍按当前资产执行，日志另需 logs 权限。集群指标和 Pod 日志保持原有策略。中间件尾部快照可能漏行，同页同组件相同文本只展示一次。请先在来源脱敏，限制数据库和备份读取权限。

### 部署和恢复

- macOS 与 Linux 的 Compose 部署在项目根目录的 .env 中设置下面这一行，保留其他已有配置。运行 `./deploy.sh compose`，归档库不发布宿主机端口。使用 `docker compose ps` 检查服务。默认部署保持关闭。

  ```dotenv
  COMPOSE_FILE=compose.yaml:deploy/archive/compose.yaml
  ```

- Helm 接入单独部署的 ClickHouse。准备专属 atlas 库和 atlas 用户，允许建表、写入和查询。使用同命名空间 Secret 提供 ATLAS_ARCHIVE_URL 和 ATLAS_ARCHIVE_PASSWORD，通过 `--set archiveSecret=atlas-archive` 引用。外部连接应使用 HTTPS。原生 YAML 可用 `helm template atlas-ops deploy/helm/atlas-ops --set archiveSecret=atlas-archive` 渲染后部署。只有 operations 读取归档凭据，cloud 仅开启入队。不同租户必须独立部署归档库，禁止共用。
- 管理员在监控中心查看待同步、已同步和过期计数。后台每批最多 256 条，失败后按 1 到 60 秒退避。状态反映最近一次检查，空闲时约 30 秒一次。归档离线不影响核心就绪检查，可改用短期窗口。检查 `docker compose logs --tail=50 operations archive`、卷可用空间与权限。恢复后确认待同步回落。
- PostgreSQL 同一事务只登记采样引用。网络超时可能重发，查询按来源、对象、时间、组件及最新版本去重。已同步统计发送条数。原始日志超过 7 天或指标超过 30 天可能在补传前被清理，过期计数仅统计整条样本已不存在的情况。应在最短窗口内恢复服务。ClickHouse 查询按时间截断，TTL 的物理清理随后台合并执行。
- 停用前先让队列排空，移除 .env 的 COMPOSE_FILE 配置并重新部署基础服务，单独停止归档容器。定期在停写并停止归档库后配套备份 archive-data 与 archive-auth 卷，加密保存，恢复时与 PostgreSQL、应用数据和密钥保持同一实例。仅恢复 PostgreSQL 无法恢复已发送的长期数据。禁止用 down -v 停止正式实例。
