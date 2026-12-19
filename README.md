# Atlas Ops

面向私有化部署的中文运维管理平台，集成多云资源、Linux 机器、Kubernetes、指标与日志。仪表盘可按项目定位异常，查看规则依据和建议，认领事件后跟踪恢复。每次选择一个云产品，独立配置、生成计划、应用和同步状态。设计借鉴 OpenSible 的异步自动化流程，代码、页面、资源模板和 Git 仓库独立维护。原目录不参与运行。Kubernetes 导航参考 [Kuboard 的工作负载视图](https://kuboard.cn/zh/guide/workload/) 和 [资源全景图](https://kuboard.cn/zh/guide/ops/resource-map)。

[项目规划](docs/01-project-plan.md) · [产品需求](docs/02-product.md) · [业务架构](docs/03-architecture.md) · [部署手册](deploy/README.md) · [整体验收](ACCEPTANCE.md)

[可视化巡检、资源拓扑、消息和商业授权](docs/16-console.md)

[独立租户启动、变更审批、顺序巡检和 CSV 账单](docs/15-governance.md) · [示例账单](web/billing-template.csv)

[机器与诊断手册](docs/10-operations.md) · [私有化试点、备份恢复与发布条件](docs/11-delivery.md)

[本地监控实测](docs/08-observability.md#本地监控实测)覆盖 Linux 采集、日志、签名告警、PostgreSQL 和 Kubernetes APM。本机集群缺少 Metrics API，节点页显示可分配容量与 Ready 状态。详见[实测记录](ACCEPTANCE.md)。

## 稳定性与运行检查

Compose 默认运行两个中心 Worker，共享本机文件锁，一主一备。管理员打开[巡检与告警](http://127.0.0.1:9210/#monitor)，点击「中心 Worker」查看主节点、接管时间和备用心跳。详见[接管边界](docs/12-stability.md#中心-worker-主备)。

通过 `curl -i http://127.0.0.1:9210/ready` 检查网关、内部服务、核心数据库与 Worker 是否就绪。进程存活检查使用 `/health`。就绪异常时先检查 `docker compose ps` 和数据卷，不要自动重发可能已提交的云变更。Worker 轮流处理四类队列，机器巡检和清理按批释放写锁。详见[稳定性与故障处理](docs/12-stability.md)。

本轮[验收记录](ACCEPTANCE.md)覆盖 181 项 Python 测试、界面联调、隔离并发上报、停服恢复与三种部署方式。仍采用单副本架构，客户生产容量和可用性需单独验收。

## 从哪里开始

| 目标 | 入口与说明 |
|---|---|
| 查看项目运营情况 | 打开[运维仪表盘](http://127.0.0.1:9210/#home)，按分组、项目、环境和云筛选。切换 24 小时或 7 天任务趋势，按项目对比资源、采样、任务失败与告警。 |
| 定制登录首页 | 在仪表盘选择范围和周期，点「保存当前视图」并勾选「设为登录首页」。下次从[控制台根地址](http://127.0.0.1:9210/)打开时自动使用。详见[个人视图](docs/09-dashboard.md#个人视图)。 |
| 管理业务分组 | 在[项目分组](http://127.0.0.1:9210/#projects)中组织跨云项目。分组支持交叉归类，沿用资源级授权。详见[分组与统计口径](docs/09-dashboard.md)。 |
| 规划网络 | 在「地址池」预留网段，用[网络基座](docs/05-network.md)组合创建 VPC、子网、安全策略、NAT 和路由。AWS 可选 S3 网关端点。各云支持项见指南。 |
| 交付或纳管资源 | 在「创建与纳管」选择 AWS、阿里云或 GCP 的具体产品。5 类共 24 项，支持[主机与安全组联建、已有资源发现和导入](PROVISIONING.md)。 |
| 在独立私网安装组件 | 在「云账号 → VPC Worker」登记节点，按账号和 VPC 分派。支持[同网预检接管、存量主机安装和 Nginx 版本切换](docs/06-workers.md)。 |
| 接入和维护机器 | [机器管理](http://127.0.0.1:9210/#machines)可接入 Linux 主机或关联已纳管云服务器，设置阈值、负责人和维护窗口，查看趋势、认领事件。 |
| 查看事故工单 | 打开[事故工单](http://127.0.0.1:9210/#tickets)，查看站内通知、自动建单、15 分钟超时提醒、处理记录和复盘结单。[值班手册](docs/14-oncall-costs.md) |
| 变更审批 | 计划生成人在资源详情提交申请，另一位授权人到[变更审批](http://127.0.0.1:9210/#changes)复核。开启双人复核的连接必须提交变更单。批准会执行真实应用。 |
| 可视化巡检 | 在[运维编排](http://127.0.0.1:9210/#runs)混合配置最多 30 步云资源漂移和中间件健康检查，支持异常跳转、个人模板、指定首次执行时间、周期调度、暂停和恢复。[使用说明](docs/16-console.md#设置定时巡检)。 |
| 查看上下游 | 打开[资源拓扑](http://127.0.0.1:9210/#cmdb)，查找资源、机器和集群的明确绑定与依赖关系。 |
| 查看通知 | 从顶栏铃铛进入[消息中心](http://127.0.0.1:9210/#messages)，按工单、审批、编排、云任务和巡检分类查看。 |
| 管理席位 | 管理员进入[商业授权](http://127.0.0.1:9210/#license)查看实例和用量。默认不限制席位。[离线签发与安装](docs/16-console.md) |
| 导入费用 | 管理员在[账单导入](http://127.0.0.1:9210/#billing)按连接、月份和币种导入 CSV 账单。先预览汇总，再确认保存。 |
| 分析月度成本 | 管理员进入[成本分析](http://127.0.0.1:9210/#costs)，按云和项目查看各币种内部估算、预算占用、未计价类别，直接调整预算。实际账单通过 CSV 单独导入。 |
| 值班处理 | 从仪表盘「机器健康 → 查看告警」进入[巡检与告警](http://127.0.0.1:9210/#monitor)，筛选未认领机器事件、填写处理意见并查看日志。资源告警卡片直接打开云资源异常。[使用说明](docs/07-monitor.md) |
| 接收机器告警 | 管理员在「机器管理 → 告警投递」查看触发、恢复和管理关闭通知的结果。可选 [HTTPS Webhook 配置与验签](docs/13-alerts.md)，默认关闭。 |
| 检索日志 | [日志中心](http://127.0.0.1:9210/#logs)按权限查询机器增量、组件快照和 Pod 日志。机器与组件日志保留 7 天。 |
| 查看指标和日志 | [监控中心](docs/08-observability.md)展示主机容器资源趋势、日志片段、集群节点和应用性能。新建集群可选装 OpenTelemetry。 |
| 排查异常 | 打开[巡检与告警](docs/07-monitor.md)，按资产发起 Terraform 漂移检测或容器健康检查，查看云任务及部署异常。 |
| 导入和管理集群 | 管理员进入[集群管理](http://127.0.0.1:9210/#cluster)，点击「＋ 导入集群」。支持上传文件或粘贴 kubeconfig。[操作步骤](#集群管理) |

**首次使用可直接本地预览。** 真实执行前按[状态后端手册](docs/06-workers.md)配置版本化 S3 桶和独立凭据。旧资产先离线迁移。当前适合受信任团队单实例使用。三云实测范围和商用前缺口见[验收报告](ACCEPTANCE.md#尚未覆盖)。

## 快速部署

**机器和中间件支持[独立历史归档](docs/08-observability.md#独立历史归档)。** 可选启用 ClickHouse，在监控中心查看 90 天趋势，在日志中心检索 30 天采样日志。归档中断时短期窗口仍可用，管理员可查看积压。新安装默认关闭。

**当前版本使用 PostgreSQL 16。** Compose 自动启动数据库。原生进程需设置 ATLAS_DATABASE_URL，Kubernetes 与 Helm 需预建 atlas-postgres Secret。旧版实例先按[数据库迁移、连接池、任务队列与备份手册](docs/17-postgresql.md)停写、试迁及核对结果，再切换应用。

| 方式 | 项目根目录命令 |
|---|---|
| Docker Compose | `./deploy.sh compose` |
| 原生 Kubernetes 清单 | `ATLAS_CONTEXT=docker-desktop ./deploy.sh yaml` |
| Helm | `ATLAS_CONTEXT=docker-desktop ./deploy.sh helm` |
| 本机进程 | `./run.sh` |

选择一种方式启动即可。Compose 通过 `docker compose exec -T iam cat /data/initial-password` 获取首次登录密码。原生清单和 Helm 需要节点能访问镜像。远程镜像、Secret、持久卷、Ingress、部署及停机步骤见 [部署手册](deploy/README.md)。

## 在本机启动

先通过环境变量设置专属空库 ATLAS_DATABASE_URL。已在当前目录准备 Python 3.12 虚拟环境。新机器需提供 python3.12，首次启动会安装 requirements.txt。建议 macOS 或 Linux。浏览器端无需编译。

```sh
./run.sh
```

浏览器打开 [本机控制台](http://127.0.0.1:9210)。用户为 `admin`。在另一个终端读取首次启动生成的随机密码。

```sh
cat var/initial-password
```

登录后进入「用户与授权」，编辑 admin 并设置至少 12 位的新密码。修改后当前会话会失效，初始密码文件会被移除。也可以首次启动前设置 ATLAS_ADMIN。后续更改环境变量不会重置已有账号。

默认 `ATLAS_LIVE=0`，未选择云账号时仅生成本地预览。管理员可通过「云账号」接入并启用独立执行身份，详见[云账号与主机联建指南](PROVISIONING.md)。仅供离线演示时同时设置 `ATLAS_ALLOW_CONNECTIONS=0`。默认不接入任何集群。配置变更可复制 .env.example 为 .env，限制该文件权限并重启。run.sh 会使用 shell 读取它，只使用自己维护的配置文件。关闭前先等执行中的任务结束，按 Ctrl+C 停止服务。

## 开始使用

1. 打开「创建与纳管」。例如选择 AWS、网络、VPC，填写名称 `lab-net` 和 CIDR `10.20.0.0/16`。可选「网络基座」自动联建子网、路由、共享安全策略、NAT 和端点，或仅创建 VPC。先核对方案，再保存本地预览。
2. 进入「资源与任务」查看项目、环境、状态、期望参数和操作人。筛选支持云、类型和状态。预览记录不代表云上已有该资源。
3. 需要云端操作时，进入「云账号」完成只读验证并手动启用。已有预览可在「调整参数」中选择相同范围的连接，再提交计划或导入。新建资源会先生成计划，核对变更字段后再单独应用。真实操作可能产生费用。
4. 已有资源可进入「资源与任务 → 发现已有资源」，选择账号和产品查询。VPC 行可点「查看拓扑」核对路由、出口和登记归属，详见[网络拓扑](docs/05-network.md#存量网络拓扑)。勾选最多 20 项逐项核对参数后提交，详见[发现与批量纳管](PROVISIONING.md#发现与批量纳管)。也可以选择「按 ID 纳管已有资源」，填写 Provider 的导入 ID 以及与云端一致的参数。导入使用 [Terraform CLI import](https://developer.hashicorp.com/terraform/cli/commands/import)，首次导入只读云端对象并写入该资产绑定的状态后端（默认 S3）。导入后单独生成计划查看差异。不会自动扫描整个账号。导入前应确认对象没有被其他 Terraform 状态管理。
5. 依赖项可手工填写，也可以引用同一连接、云、项目、环境和区域内有权限查看的已纳管对象。GCP 全局网络可跨区域引用。引用保存为 ID 或 URL，后续不会级联修改依赖。

| 类别 | AWS | 阿里云 | GCP |
|---|---|---|---|
| 网络 | VPC、Subnet | 专有网络、交换机 | VPC Network、Subnetwork |
| Kubernetes | EKS 控制面、托管节点组 | ACK 控制面、节点池 | GKE Standard，含默认节点池参数 |
| 服务器 | EC2 | ECS | Compute Engine |
| 负载均衡 | ALB/NLB、目标组、监听器 | CLB、监听器 | 内部直通网络负载均衡的区域后端服务、转发规则 |
| 数据库 | RDS | 云数据库 RDS | Cloud SQL |

服务器可随主机新建安全组或专属防火墙规则，按中间件主机端口授权，也可沿用已有策略。其他产品依赖的安全组、IAM 角色、证书、实例组、健康检查、私有服务连接等前置资源按所选产品自备。云端可用规格、引擎和 Kubernetes 版本由对应区域与账号决定。EKS 和 ACK 的控制面与节点池可以分别纳管。GKE 当前使用集群内节点参数。数据库账号的后续管理仍在云端进行。

### 三云配置

本机 Worker 使用 PATH 中的 Terraform。验收版本为 1.15.8。Provider 锁定为 hashicorp/aws 6.60.0、aliyun/alicloud 1.274.0 和 hashicorp/google 7.46.2。支持多套项目、环境和区域绑定的账号。下表介绍可选的 Worker 默认身份。需要严格隔离云账号时请分开部署、分开数据目录和凭据。

| 平台 | 本机凭据方式 | 导入 ID 示例 |
|---|---|---|
| AWS | AWS_PROFILE 对应的命名配置或执行环境的 IAM 身份 | VPC 使用 vpc-…，EC2 使用 i-…，EKS 使用集群名 |
| 阿里云 | Worker 环境提供 ALICLOUD_ACCESS_KEY、ALICLOUD_SECRET_KEY | ECS 使用 i-…，VPC 使用 vpc-… |
| GCP | ATLAS_GCP_PROJECT 设置项目，GOOGLE_APPLICATION_CREDENTIALS 指向凭据文件，或配置应用默认凭据 | 虚机使用 projects/PROJECT/zones/ZONE/instances/NAME |

仅需要启用的云需要凭据。具体导入格式以对应 Provider 资源的 Import 小节为准。同一资源可能支持多个 ID 表达形式，请统一采用规范 ID。平台会拦截同一产品、区域、导入 ID 的重复登记，无法判断不同别名是否指向同一个对象。

未选连接时使用 Worker 默认身份真实执行需 `ATLAS_LIVE=1`，并确保云服务和 Worker 配置一致。计划保存一小时，应用前校验摘要和原始配置。允许撤销平台联建的入站规则。其他删除、替换或重新创建已纳管主对象的计划会被阻止。同步使用 refresh-only。当前没有销毁入口。请保留状态目录，避免在同一实例上更换云账号。不要将导入权限授予不应接触该云账号其他资源的人员，平台不会通过云标签推断对象真实归属。

### 服务器与中间件

新建服务器时可以同时选择 Valkey、PostgreSQL、RabbitMQ、MariaDB 和 Nginx。每项可选镜像版本、端口、CPU、内存，另有最大内存、连接数、频道数或工作进程数。镜像标签清单在 services/middleware.py。需选能运行启动脚本的 Ubuntu / Debian 镜像，具备 cloud-init 或 Google Guest Agent、systemd 以及软件源和容器仓库访问能力。

未选择 VPC Worker 时，通过 EC2/ECS user_data 或 GCP metadata_startup_script 安装 Docker 并启动容器。默认绑定 127.0.0.1。填写授权来源并联建策略的组件使用 0.0.0.0 监听，需核对网络已有规则。数据库等使用持久化卷，密码在来宾机生成，保存在受限目录 /etc/atlas。RabbitMQ 用户为 atlas。所有选中服务健康检查成功后生成 /etc/atlas/initialized。可在来宾机用 `docker ps`、`docker logs atlas-postgresql` 和启动日志核对。云资源创建成功与来宾机初始化成功分别确认。启动脚本模式需在来宾机核验。选择 VPC Worker 时可在平台查看部署回执，并对已部署组件安排周期巡检。已纳管主机单独安装的 Nginx 可切换版本并在启动失败时尝试恢复旧容器。重新提交服务器参数不会替换已有容器。

### 机器、集群与历史数据

- [机器管理](http://127.0.0.1:9210/#machines)支持按主机名、系统和负责人搜索，按负载或心跳排序。主机详情展示运行时长、采样峰值与事件。独立接入的机器也可在监控中心选择。
- [集群管理](http://127.0.0.1:9210/#cluster)展示 Pod 节点、异常原因和重启数，Node 展示版本和可分配资源。点击「历史快照」可在集群暂时不可达时回看。
- [巡检与告警](http://127.0.0.1:9210/#monitor)可查看单项巡检最近 30 天内最多 500 条结果。[日志中心](http://127.0.0.1:9210/#logs)支持按级别检索机器与组件日志、回看手动保存的加密 Pod 日志。
- 数据使用 PostgreSQL 数据库和持久卷。集群快照在读取时生成，保留 24 小时。具体字段、数量限制与备份要求见[数据留存说明](docs/08-observability.md#数据留存与回看)。

### 监控中心

[集群管理](http://127.0.0.1:9210/#cluster)默认进入集群总览，按命名空间查看异常、重启、资源分布与事件。点击资源卡进入列表，点击异常定位对象。资源树支持中文和 Kubernetes 类型搜索。管理员点击「性能监控」进入对应集群。

[本机集群看板](http://127.0.0.1:9210/#observe/k-docker-desktop)支持节点筛选、15 分钟 / 1 小时 / 3 小时趋势、按命名空间查看 Pod 资源排行和应用诊断。后台按分钟采样。界面分别报告采集器连通性和业务上报情况。

选择中间件时默认勾选指标与日志，可逐项取消。主机每分钟更新本地快照。使用新版 VPC Worker 且符合授权条件时，部署成功后自动安排每 15 分钟回传。打开[本机监控中心](http://127.0.0.1:9210/#observe)查看 24 小时采样、7 天按小时趋势和 30 天按 6 小时趋势。日志另需 logs 权限。

管理员可在新建 EKS、ACK、GKE 时勾选 APM，完成资产 ID 和可信集群上下文绑定后自动提交安装。已有集群可直接从监控中心安装。仪表板支持节点资源、服务 Span 数、错误率和平均耗时。应用需要接入 OTLP。详见[绑定、采集范围与限制](docs/08-observability.md)。

### 巡检与告警

授予相同资源范围的 `view` 和 `monitor` 后，可立即检查或安排每 15 分钟、每小时、每 6 小时、每天检查。中心 Worker 对比云端和已保存的 Terraform 状态。私网节点回报每个组件的 Docker 健康状态。告警页还会列出云任务失败和部署超时。系统不自动修复。详见[排查方法、接口与限制](docs/07-monitor.md)。

## 控制台导航

[运维仪表盘](http://127.0.0.1:9210/#home)按项目展示任务、机器、集群和告警。侧栏分为工作空间、资源管理、可观测性和系统管理。顶栏可切换明暗主题，窄屏可用菜单按钮打开侧栏。已打开旧页面时，按 ⌘ Shift R 或 Ctrl Shift R 刷新。

- 按 ⌘ K 或 Ctrl K，输入功能、云资源、机器或集群名称。用方向键选择，回车打开。搜索结果受账号权限限制。
- 顶栏「平台就绪」反映内部服务状态，页面可见时每分钟复查，也可点击手动检查。外部集群、云连接和采集状态需要分别查看。
- 参见[仪表盘与项目分组](docs/09-dashboard.md)。

## 集群管理

进入集群后，点击命名空间标签或手动填写名称。选择 Deployment 或 StatefulSet 后，可按状态筛选并叠加关键词。列表标题显示匹配数和总数。「已缩至零」表示期望副本为 0，业务是否应该运行仍需结合发布计划判断。

### 浏览器导入

1. 以管理员登录[集群管理](http://127.0.0.1:9210/#cluster)，点「＋ 导入集群」。远程访问请使用 HTTPS。
2. 上传可信 kubeconfig 文件，或粘贴 YAML / JSON，点击「读取上下文」。Mac 文件选择窗口可按 ⌘ ⇧ G 并输入 `~/.kube/config`。整个文件会发送到平台解析，建议使用仅含目标集群的最小权限配置。
3. 选择上下文、初始命名空间和平台归属。接入本机 Docker Desktop 可选择 `docker-desktop`，来源选「自建 / 本地」，项目可填 `platform`，环境可填 `dev`。平台运行在 Docker Desktop 容器且原地址为本机 6443 时，勾选改用 `https://kubernetes.docker.internal:6443`。核对显示的实际地址，原文件不会被修改。
4. 点击「测试连接」，确认版本和命名空间 Deployment 读取权限。点击「确认导入」后自动切换到新集群，无需改环境变量或重启。初始命名空间只是默认视图，访问范围由平台规则和 Kubernetes RBAC 共同决定。导入前检查现有通配授权。
5. 「解除纳管」移除本平台的活动凭据，不删除集群、不撤销源凭据、不清除授权规则。再次使用相同别名需要原项目、环境、云、初始命名空间和 API 地址一致。令牌到期需用新凭据重新接入。

支持不超过 340 KiB 的自包含 v1 Config，使用内嵌 Token 或客户端证书及私钥，私有 CA 需内嵌。连接测试需要允许读取 /version 和列出目标命名空间的 Deployment，测试失败不会保存。文件路径引用、exec、外部身份插件、代理、跳过 TLS 校验均不支持。使用云厂商动态认证的配置请走下方受信任的部署配置方式。浏览器导入只建立管理连接，不执行 Terraform 纳管，不自动安装 APM。集群服务必须能够访问目标 API Server。

### 部署配置方式（可选）

保留显式配置的 kubeconfig 上下文。部署配置的别名优先，无法从浏览器移除。创建 EKS、ACK 或 GKE 后仍需单独接入上下文。

```sh
KUBECONFIG=/absolute/path/to/kubeconfig
ATLAS_CLUSTERS='{"lab":{"context":"my-lab","project":"platform","environment":"dev","cloud":"aws"}}'
```

集群服务需要 kubectl。配置后进入「集群管理」，选择别名和名称空间。名称空间下拉需要集群级 Namespace 查看权限，也可以直接输入已获授权的名称空间。集群操作独立于 ATLAS_LIVE，接入真实上下文后，获授权的操作会直接作用于集群。

- 进入「集群管理 → 名称空间全景」并行查看六类对象，筛选异常后点击名称定位列表。部分查询失败时，统计只覆盖可见数据。
- 浏览 18 种对象。支持 Deployment 创建向导、单对象 YAML 编辑、服务端预检、镜像更新、伸缩、重启和回滚。向导生成的 JSON 清单可直接在 YAML 编辑器中使用。
- 「资源关联」按标签选择器匹配可见的 Service 与 Pod，展示关联事件。容器日志支持多容器切换、上次运行日志和每 5 秒刷新。
- 未提供 Secret 浏览、容器终端和任意 kubectl 命令。日志、ConfigMap 和 YAML 仍可能含敏感数据。仅向可信任的维护人员开放查看、日志和变更权限。配合 Kubernetes RBAC、准入控制和 Pod 安全策略限制工作负载能力。

## 身份与交叉授权

在「用户与授权」中可限定具体云账号。新建绑定默认仅匹配未绑定云账号的范围及集群操作。升级前未填写云账号的旧授权仍按所有账号匹配，需按业务收窄。平台默认真实云身份仅管理员可执行。各连接的数量配额和内部月度预算在「云账号」中配置，详见[配额说明](PROVISIONING.md#账号授权与预算)。

管理员创建成员并设置所属组，例如 platform、finance。角色绑定可直接指定用户或 @组。每条规则的项目、环境、云、连接、资源类别、集群、名称空间和对象须同时匹配，星号表示不限。多条允许规则可叠加，显式拒绝优先。没有匹配规则则拒绝。admin 是本地引导管理员，拥有全部权限。会话有效期 8 小时，更新用户后会话失效。Worker 领取任务时重新检查账号与权限。

| 主体 | 动作 | 范围 | 效果 |
|---|---|---|---|
| @platform | view、plan、firewall | platform 项目，dev 环境，aws 云，server 类型 | 可查和生成计划 |
| @release | view、apply、firewall | 同一项目、环境、云与类型 | 可核对和应用计划 |
| @platform | view、logs、scale | cluster 类型，lab 集群，payments 名称空间 | 可观察并调整副本 |
| 某一成员 | scale | 同上且对象为 Deployment/pay | 明确拒绝该对象伸缩 |

云类别可填 network、k8s、server、lb、database。集群内对象使用 cluster，集群级对象名称空间填下划线。云资源对象填平台资源名，Kubernetes 对象使用大小写准确的 Kind/name。管理、登录、任务和集群变更请求记录在审计库中，页面展示最近 500 条。

- LDAP 使用校验证书的 LDAPS 直接绑定。配置 LDAP_HOST、LDAP_PORT、LDAP_BIND，模板必须包含一个 {user}。内部 CA 可设置 LDAP_CA。先创建 ldap:alex 账号，用户选择 LDAP 并输入 alex。用户组由本地管理。
- 通用 SSO 配置 OIDC_ISSUER、OIDC_CLIENT、OIDC_SECRET。Microsoft Entra ID / AAD 使用 AAD_ISSUER、AAD_CLIENT、AAD_SECRET，使用单租户 v2.0 签发地址。两者可以同时配置。
- 将 PUBLIC_URL 设置为实际入口地址，在身份提供方登记 PUBLIC_URL 后接 /api/iam/callback。生产入口用 HTTPS。使用授权码、PKCE、一次性 state 与 nonce、RS256 签名和签发方、受众校验。参考 [Microsoft 身份令牌验证](https://learn.microsoft.com/en-us/azure/active-directory/develop/id-tokens)。首次登录未授权时管理员可从 sso.pending 审计记录取得 oidc:sub 或 aad:sub 并创建对应账号。外部账号密码留空。

## 服务与数据

| 模块 | 默认本机端口 | 责任 |
|---|---|---|
| gateway | 9210 | 同源控制台、API 转发 |
| iam | 9211 | 登录、用户组、授权、会话与审计查询 |
| cloud | 9212 | 产品参数、资产、任务入队、巡检调度与告警查询 |
| cluster | 9213 | 上下文、命名空间、Kubernetes 操作、APM 部署与查询 |
| operations | 9214 | 机器登记、上报、事件判断、日志查询与保留期清理 |
| worker | 无 | 执行 Terraform、发现资源及检测漂移 |
| vpc-worker（可选） | 无 | 从私网出站领取安装和健康检查任务 |

默认单机运行，使用独立 PostgreSQL 数据库和配套密钥卷，中心 Terraform Worker 串行执行。私网中间件 Worker 可以按 VPC 独立部署并行工作。原生部署只监听回环地址。对外部署只代理网关端口，保持内部服务不公开。所有进程属于同一信任域。需要扩展为多副本前先改造数据库、状态存储和分布式锁。

`var/` 默认权限受限。请对数据卷做加密和备份，尤其是 PostgreSQL 备份、.postgres、密钥和 states/。状态与计划包含敏感字段。失败诊断在 states/资源记录ID/failure.log，记录 ID 位于详情页 URL 中。Worker 中断后运行中的记录会标记失败，先核对云端与绑定的状态后端，再重新计划。不要手工删除状态或复用目录来重试创建。

### Compose 可选启动方式

```sh
docker compose up -d --build --wait
docker compose exec iam cat /data/initial-password
```

Compose 使用独立命名卷，与原生运行数据分开。请勿同时占用同一网关端口。云凭据文件放在 private/cloud/aws-credentials 和 private/cloud/gcp.json，阿里云使用环境变量。使用静态集群配置时将文件放在 private/cluster/kubeconfig。使用容器内可解析的地址和证书路径，确保 UID 10001 可读。容器内默认仅提供 kubectl，若上下文依赖云厂商 exec 插件需自行扩展镜像。内部 LDAP CA 需在 compose.override.yaml 中配置挂载与 LDAP_CA。

## 验收和扩展

执行 `./verify.sh` 运行格式检查、自动化测试、界面流程、Compose 配置解析、Provider 校验和模拟计划。需要 Python 3.12、Node.js 24、npm、Docker Compose、Helm 与 Terraform，首次运行需要下载依赖。数据库测试默认启动一次性 PostgreSQL 容器。验收流程不连接实际三云和 Kubernetes。详细范围在 [整体验收报告](ACCEPTANCE.md)。

新增云产品时在 services/catalog.py 定义字段、渲染规则和关联参数，在 scripts/validate.py 补齐样例。每条资产使用独立 Terraform 状态，主对象统一命名 managed，按需附带用户明确选择的关联对象。界面根据产品定义生成表单。新增中间件时同步提供版本、启动参数和健康探针。

