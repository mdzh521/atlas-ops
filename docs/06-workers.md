# 多 VPC 执行与 S3 状态

## 巡检能力

中心 Worker 使用已有状态后端检测漂移。私网节点升级后可对自己成功部署的组件执行 Docker 健康检查，需要目标机提供 timeout 和 Docker 命令。启用、暂停及告警排查见[巡检与告警](07-monitor.md)。

## 执行边界

云资源指定所属项目、环境、云连接和区域。中心 Worker 使用云 API 创建网络、主机、集群、负载均衡和数据库，并执行导入、计划、应用与状态同步。它需要能访问对应云 API、Provider 来源和 S3。业务子网之间无需为执行任务建立对等连接。实际应用间通信仍需规划路由、DNS、安全组、ACL 和服务认证。

参考 OpenSible 的 HTTP 领取、心跳和结果回传机制，Atlas 将每个私网节点绑定到一条云连接和一个 VPC。中心负责 Terraform，私网节点负责新主机和符合条件的存量主机的目录中间件部署。节点无平台数据库挂载，不接收云密钥、Terraform 状态、主机密码或任意脚本。

```mermaid
flowchart LR
 U[平台用户] --> G[HTTPS 网关]
 G --> C[云服务与任务队列]
 T[中心 Worker] --> C
 T --> P[AWS / 阿里云 / GCP API]
 T --> S[独立 S3 状态桶]
 A[VPC A Worker] -->|主动领取和回报| G
 B[VPC B Worker] -->|主动领取和回报| G
 A -->|SSH| X[A 内的 10.0.1.8]
 B -->|SSH| Y[B 内的 10.0.1.8]
```

## 配置 S3

部署模板和原生启动脚本默认要求真实资源执行使用 S3。无状态的本地预览、云连接验证及只读发现不写远程状态。仅在明确需要旧版单机模式时设置 ATLAS_STATE_REQUIRED=0 并留空桶和区域。已固定到 S3 的资产无法回退到本地执行。

1. 准备专用 S3 桶，开启版本控制，阻止公开访问。不同平台实例使用独立桶或独立前缀。每条资产的对象路径为 `<prefix>/<资产 UUID>/terraform.tfstate`。保持租户数据卷、数据库和状态前缀一一对应。
2. 使用独立 IAM 身份。桶权限需要 GetBucketVersioning 和 ListBucket，迁移检查还要 ListBucketVersions。状态对象需要 GetObject 和 PutObject，锁对象 `terraform.tfstate.tflock` 需要 GetObject、PutObject 和 DeleteObject。仅授权平台前缀。使用自定义 KMS 密钥还需相应加解密和数据密钥权限。参考 [HashiCorp S3 后端](https://developer.hashicorp.com/terraform/language/backend/s3)。
3. 中心 Worker 挂载独立凭据文件。使用以下 INI 结构，替换占位内容，临时凭据另加 aws_session_token。仅对运行用户开放读取，避免提交到 Git。文件必须由可信管理员维护，过期前轮换。

```ini
[atlas-state]
aws_access_key_id = REPLACE_ME
aws_secret_access_key = REPLACE_ME
```

4. Compose 将文件放在 private/cloud/state-credentials，设置下列环境变量。原生启动额外设置 ATLAS_STATE_FILE 为凭据文件绝对路径。云资源 Provider 继续使用原有的云连接。

```dotenv
ATLAS_STATE_REQUIRED=1
ATLAS_STATE_BUCKET=your-versioned-bucket
ATLAS_STATE_REGION=ap-southeast-1
ATLAS_STATE_PREFIX=atlas-prod
ATLAS_STATE_KMS=
```

5. Kubernetes 默认在平台命名空间读取名为 atlas-state 的 Secret，键名 state-credentials。仅中心 Worker 挂载。原生清单编辑 Worker 的 ATLAS_STATE_BUCKET、ATLAS_STATE_REGION、ATLAS_STATE_PREFIX。Helm 使用下列 values。真实执行前核对“资源与任务”详情中的后端位置。

```yaml
state:
  required: true
  bucket: your-versioned-bucket
  region: ap-southeast-1
  prefix: atlas-prod
  credentialsSecret: atlas-state
  kms: ""
```

Terraform 使用原生 S3 后端、加密及 use_lockfile。保存的计划、配置文件、锁定的 Provider、故障日志仍在中心私有数据卷，计划有效期一小时。仍需加密备份该卷。S3 锁只保护单个状态对象，当前平台的中心 Worker 仍按单实例运行。

## 旧状态迁移

先冻结变更并备份整个数据卷，确保没有执行中的任务。以下示例在配置好 S3 的 Compose 项目目录运行。将 ASSET_ID 设置成资源详情 URL 末尾的 32 位记录 ID。先检查，再对相同 ID 执行迁移。不得同时在其他部署操作同一目录和前缀。

```sh
docker compose stop worker
docker compose run --rm --no-deps worker python -m services.migrate_state "$ASSET_ID"
docker compose run --rm --no-deps worker python -m services.migrate_state "$ASSET_ID" --commit
docker compose up -d worker
```

迁移脚本持有 Worker 互斥锁，检查版本控制、状态格式和目标历史，按对象不存在条件写入，回读一致才更新后端记录。原状态保存为 pre-s3.tfstate.backup，旧计划作废。目标已存在但内容完全相同时可恢复中断的迁移。不同内容不会覆盖。迁移后先同步再重新核对计划。遇到 errored.tfstate、丢失版本或未完成的应用，先恢复状态并核对真实对象，避免重复创建。未产生实际本地状态的纯预览无需迁移。

## 在每个私网部署 Worker

1. 进入「云账号 → VPC Worker」，选择已启用的连接，填写节点名称及 VPC ID。GCP 填写网络短名。保存节点 ID 和仅显示一次的令牌。每个节点使用独立令牌、SSH 密钥与信任文件。同一资产可能由多个节点接管时，所有候选节点都需要目标主机的授权与信任。令牌轮换后需同步更新文件并重启节点。
2. VPC 主机只需出站访问平台 HTTPS 网关与目标私网 SSH 端口。网关需保留 X-Atlas 和 X-Worker-Token 请求头，禁止在代理日志记录令牌。节点无需对外开放端口。每个节点一次领取一个任务，10 秒一次轮询，90 秒内有心跳显示在线。
3. 在节点的项目目录下准备 private/worker/token、private/worker/id 和 private/worker/known_hosts。分别为令牌、非交互 SSH 私钥和主机信任文件。容器用户 UID 10001 需可读，私钥权限设为 0600。建议采用专用主机证书 CA。SSH 使用 HostKeyAlias 为 atlas- 加资产 ID，密钥行示意如下。必须从可信供应链确认主机密钥，避免直接信任网络扫描结果。证书模式需要证书主机名包含相同别名。

```text
atlas-<32位资产ID> ssh-ed25519 <已核验的主机公钥>
```

4. 节点配置示例。将下列变量写入节点的运行环境，使用实际 ID、地址和专用用户。只允许节点负责的目标子网。不同 VPC 即便重叠也应各自独立部署。

```sh
export ATLAS_GATEWAY=https://atlas.example.com
export ATLAS_AGENT_ID=replace-with-worker-id
export ATLAS_AGENT_VPC=vpc-0123456789abcdef0
export ATLAS_AGENT_CIDRS=10.0.1.0/24,10.0.2.0/24
export ATLAS_SSH_USER=atlas
docker compose -f deploy/vpc-worker/compose.yaml up -d --build
```

Kubernetes 私网节点可使用 deploy/vpc-worker/worker.yaml。在目标命名空间准备同名 atlas-vpc-worker ConfigMap 和 Secret。ConfigMap 写入上面五个变量，Secret 包含 token、id、known_hosts 三个键。将独立 Worker 镜像发布至本方可访问的仓库并修改清单镜像引用。每个独立网络使用自己的部署和凭据。此节点无需 Kubernetes API 权限。

## 创建与验收

选择「创建与纳管 → 服务器」，选择已绑定的云连接、正确子网和组件，再指定 VPC Worker。AWS 和阿里云使用子网或交换机 ID，GCP 使用本项目的子网短名。Terraform 在主机创建前读取子网所属 VPC，并与节点绑定值比较。未选节点时沿用主机启动脚本。两种方式不会同时下发。

目标需要 Ubuntu 或 Debian、可使用的 SSH 用户公钥、能以 sudo 非交互运行安装脚本的专用账号及可达的软件源和容器镜像源。该 SSH 身份有主机管理权限，必须单独保护并限定来源。专属安全组须添加 TCP 22，建议仅授权节点的固定私网 /32。已有安全组需自行核对访问规则。完全离线网络还需内部镜像和软件源。

角色需具备相应范围的 plan 或 apply，以及 deploy 权限。联建安全组还需要 firewall。应用成功并回读私网地址后，中心在同一事务登记独立部署任务。节点领取时复核发起人、云连接、目标 VPC 和资产身份。主机密钥和允许网段在节点本地校验。只下发目录参数，节点按自身版本生成安装脚本，等待容器健康后回报结果。

云资源状态与中间件状态分开展示。排队和正式执行的有效期各为 30 分钟。支持新版协议的节点还会在两者之间进行私网预检。节点可等待约 4 分钟让 SSH 就绪，安装最长 20 分钟。超时、失联或失败后应先检查目标机容器、/etc/atlas 和日志，再从资产详情手动重试。旧回执、重复回执和其他节点的结果不会被接受。停用或轮换不能中断已经开始的命令。健康回执表示当次部署结果。选装主机采集端后，私网节点可在后续巡检中回传指标与日志，见[监控中心](08-observability.md)。


## 同一 VPC 内的调度和接管

升级顺序为先更新中心，再逐台更新私网节点。旧节点仍能接收指定给自己的新机初始化任务。升级节点并完成首次心跳后，页面会显示「可领取」或「忙碌」。每个 Worker 实例须单独登记，不能让多个副本共享同一身份。

选择「自动调度」后，入队时记录同一云连接、同一 VPC 内已启用节点的清单。支持协议 2 的空闲节点主动领取，每个任务同时只有一份有效领取凭据。新增节点不会自动加入已排队任务，人工重试时重新生成候选清单。休眠、离线或旧版节点无法主动领取自动调度任务。自动调度不会打通不同网络，业务系统之间的跨 VPC 访问仍需单独配置路由和授权。

| 阶段 | 行为 | 接管策略 |
|---|---|---|
| 排队 | 等待空闲节点领取 | 当次排队最多 30 分钟 |
| 预检 | 校验节点、目标网段、SSH 主机密钥及可达性，心跳续约 | 60 秒没有续约或预检失败，下次轮询可由未尝试过的候选节点领取。每个节点每轮最多一次 |
| 启动确认 | 网关复核领取凭据、用户权限、云连接、目标 ID 和地址 | 失效或重复的启动请求被拒绝 |
| 执行 | 只有收到启动许可的 Worker 可以执行安装 | 即使节点失联也不会自动重放命令。超时或失败后人工检查再重试 |
| 回执 | 核对节点与领取凭据 | 其他节点和旧凭据无法覆盖结果 |

设置 ATLAS_IMAGE_MIRROR 可使用内部镜像仓库，例如 registry.internal:5000/ops。该值不含协议、用户名或密码。原镜像 nginx:1.28-alpine 将使用 registry.internal:5000/ops/nginx:1.28-alpine。仓库需要事先同步目录中的原始路径和版本。目标机的 Docker 服务须具备证书信任和拉取权限。将相同配置应用于所有候选节点。Kubernetes 使用节点 ConfigMap，Compose 使用节点运行环境。镜像仓库不替代操作系统软件源。

## 存量主机安装及版本切换

1. 在「资源与任务」打开已绑定云连接、状态为已纳管且无既有启动组件配置的主机。若未显示安装入口，先同步状态。AWS 和阿里云需要可核验的 VPC ID，或能匹配同连接已登记的子网和网络基座。GCP 使用本项目的网卡网络地址。仅凭私网 IP 不推断网络。
2. 在 SSH 信任文件中绑定该资产的主机密钥。准备协议 2 节点，确保来源允许访问 TCP 22。非空且没有本资产归属标记的 /etc/atlas 目录会阻止安装，避免覆盖已有配置。
3. 点击「安装中间件」，选择组件版本、CPU、内存、端口、组件参数和调度方式。存量安装只监听 127.0.0.1，保留现有云端安全策略，不会更改 Terraform 启动脚本。申请人需要 view、plan 和 deploy。更换申请会使旧审批链接失效。
4. 复核人需具备 view、apply 和 deploy，在一小时内点击「批准部署」。启用双人复核的连接需要不同授权人批准。排队时绑定主机 ID、私网地址和 VPC，领取和启动前复核。部署中不允许同时提交该主机的 Terraform 变更。
5. 对通过此入口单独安装且已回报健康的 Nginx，可发起版本切换。仅允许目录中的其他版本，端口和运行参数保持不变。切换前拉取目标镜像并保留旧容器，切换时会短暂停机。启动或健康检查失败时脚本尝试恢复旧容器。主机断电、Docker 故障、脚本被强制终止时无法保证恢复。需在主机核对服务、旧容器和失败容器，确认后再重试。数据库、缓存和消息队列尚不支持自动版本切换。
