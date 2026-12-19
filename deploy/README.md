# Atlas Ops 部署手册

在项目根目录执行以下命令。Compose、原生 YAML、Helm 任选一种即可。三种方式使用同一份镜像 `atlas-ops:0.1.0`，默认未绑定云账号，未选择账号时仅本地预览，默认没有任何可操作的集群上下文。首次登录用户名为 admin，首次登录后请更改随机密码。

## PostgreSQL

Compose 自动配置独立 PostgreSQL 容器和数据库凭据卷。原生 YAML 与 Helm 需在部署前创建同一命名空间的 atlas-postgres Secret，包含 ATLAS_DATABASE_URL 键，指向该实例专属 PostgreSQL 空库或已迁移的数据库。Helm 使用 databaseSecret 指定其他 Secret 名称。升级旧实例请先按[迁移和恢复手册](../docs/17-postgresql.md)操作。仅更新容器镜像无法完成迁移。

## 可选 ClickHouse

按[独立历史归档](../docs/08-observability.md#独立历史归档)启用 Compose 附加服务，或通过 Helm 的 archiveSecret 接入专属实例。请为两个归档卷安排配套备份。仅启动基础清单时保留 PostgreSQL 短期查询。

## 浏览器接入 Kubernetes

升级网关与 cluster 服务后，管理员可按[浏览器导入说明](../README.md#浏览器导入)直接接入已有集群。保持数据卷可写并加密备份 PostgreSQL 和 cluster.key，缺少密钥将无法解密凭据。数据库和密钥卷需要配套恢复，须限制卷和备份访问。反向代理应启用 HTTPS，关闭凭据请求正文记录。匿名和非管理员无法调用导入接口。保留原有静态上下文配置。

## 可选的机器告警通知

部署默认不向外发送告警。仅在 operations 配置 ATLAS_ALERT_URL 和 ATLAS_ALERT_KEY。Helm 通过 alertSecret 引用已有 Secret。[接收协议、配置及故障排查](../docs/13-alerts.md)。

## 稳定性升级

新版镜像、Compose、YAML 与 Helm 需配套更新。先排空任务并备份数据卷，为本次构建使用独立镜像标签。就绪检查改用 /ready，Kubernetes 存活检查使用 --live。网关就绪检查包含中心 Worker，旧版 Worker 缺少进度文件。故障恢复、探针阈值及隔离测试见[运行手册](../docs/12-stability.md)。

## 机器管理与日志中心升级

保留原数据卷，升级全部六个中心服务。新增 operations 仅在内部监听 9214，数据库随启动创建。对外只开放 HTTPS 网关。[Linux 采集器](../docs/10-operations.md)独立安装。升级前按[交付手册](../docs/11-delivery.md)演练备份恢复。

## 监控中心升级

先更新中心六个服务，再按[节点手册](../docs/06-workers.md)重新构建和部署各 VPC Worker。新增数据库表随启动建立。新选组件可配置本机采集端，已部署主机不会自动变更。集群安装另需正确的 ATLAS_CLUSTERS、可信 kubeconfig、可拉取 OpenTelemetry 镜像的节点。详见[权限、安装流程与生产限制](../docs/08-observability.md)。

## 已有实例升级巡检功能

等待正在执行的任务结束，备份数据卷和状态后端。更新中心镜像并保留原卷，云服务与中心 Worker 启动时自动建立巡检表。Kubernetes 和 Helm 建议使用新镜像标签并确认工作负载已切换。健康巡检还需在每个私网更新[独立 VPC Worker](../docs/06-workers.md)，旧节点不会领取健康检查。无需为巡检增加入站端口。升级后先做[单次检查](../docs/07-monitor.md)，再启用周期。

## Docker Compose

```sh
./deploy.sh compose
docker compose ps
docker compose exec -T iam cat /data/initial-password
```

等价启动命令为 `docker compose up -d --build --wait --wait-timeout 180`。本机已有镜像时可直接用 `docker compose up -d --no-build --wait`。打开 [本机控制台](http://127.0.0.1:9210)。只发布网关到回环地址，六个容器均有健康检查。首次构建需要可以访问 Docker Hub、registry.k8s.io 和 PyPI。停止用 `docker compose down`。保留命名卷以便重启恢复，不要附加删除卷的参数。

可复制 .env.example 为 .env，调整 ATLAS_PORT、PUBLIC_URL 和身份源变量。云凭据、kubeconfig 文件路径见 [主文档](../README.md)。如使用已有仓库镜像，先将其拉至本机，再设置相同的 ATLAS_IMAGE 并使用 --no-build。构建命令只给本地镜像打标签，不发布。

## Kubernetes 准备

使用 Kubernetes 1.24 以上集群和支持文件锁的块存储。默认申请 10Gi ReadWriteOnce 持久卷，需有默认 StorageClass 或已匹配的 PV。可在 Helm 中配置 persistence.storageClass、size 或 existingClaim。卷需允许 UID 和 GID 10001 写入。本地 Docker Desktop 已实测。六个容器共用一个 Pod 的网络，只有网关监听所有接口。其余接口只监听回环地址。IAM、云服务、集群服务、机器服务和 Worker 共用持久卷。单副本 Recreate 保证数据目录只有一个 Worker。更新有短暂停机，先等任务结束再更新。

启动脚本默认使用 kubectl 当前上下文和 atlas-ops 名称空间。生产部署前显式设置 ATLAS_CONTEXT。示例以本地集群为目标。

```sh
export ATLAS_CONTEXT=docker-desktop
export ATLAS_NAMESPACE=atlas-ops
```

Docker Desktop 下，无附加参数的快捷命令会在默认镜像缺失时尝试本机构建。也可以先运行 `./deploy.sh build`。使用其他集群前请确保节点能够获取镜像。minikube 可用 `minikube image load atlas-ops:0.1.0`，kind 可用 `kind load docker-image atlas-ops:0.1.0`，远程环境可使用自有仓库。以下示例需要替换仓库地址并具备发布权限。

```sh
export ATLAS_IMAGE=registry.example.com/platform/atlas-ops:0.1.0
docker buildx build --platform linux/amd64,linux/arm64 -t "$ATLAS_IMAGE" --push .
```

项目未向任何外部仓库发布镜像。快捷脚本的 ATLAS_IMAGE 格式为 repository:tag。默认镜像使用本机架构。建议每次发布使用新版本号，避免节点沿用缓存。

## 原生 Kubernetes YAML

```sh
./deploy.sh yaml
```

脚本创建缺失的名称空间，按 ATLAS_IMAGE 替换镜像后应用清单，并等待 Deployment 就绪。也可完全独立于 Helm 使用原生清单。以下命令假定默认镜像已在节点可用。

```sh
kubectl --context docker-desktop create namespace atlas-ops
kubectl --context docker-desktop -n atlas-ops apply -f deploy/kubernetes/atlas-ops.yaml
kubectl --context docker-desktop -n atlas-ops rollout status deployment/atlas-ops
```

名称空间已经存在时跳过第一行。清单含 PVC、Service 与 Deployment，可直接修改容器的 env、envFrom、image、卷与资源限制。删除应用并保留数据时只删除对应 Deployment 和 Service。不要删除整个清单或名称空间，二者均可能连同 PVC 一起删除。

## Helm

```sh
./deploy.sh helm
```

也可使用原生 Helm 命令。自定义版本可使用源码 Chart 或 dist 中的 tgz。

```sh
helm upgrade --install atlas-ops deploy/helm/atlas-ops \
  --kube-context docker-desktop -n atlas-ops --create-namespace --wait --timeout 5m
```

配置样例见 [values.example.yaml](values.example.yaml)。将其复制到私有路径，修改镜像、存储类、域名和已有 Secret 名称，删除不用的项，再执行 `./deploy.sh helm -f private/values.yaml`。ATLAS_IMAGE 若设置会覆盖 values 中的镜像地址。不要在相同名称空间同时使用 YAML 和 Helm 管理同名资源。

| 参数 | 用途 |
|---|---|
| image.repository、image.tag、imagePullSecrets | 镜像、版本、私有仓库凭据 |
| service.type、service.port、service.nodePort | 默认 ClusterIP，另支持 NodePort 或 LoadBalancer |
| publicUrl、ingress | 对外入口、IngressClass、域名和已有 TLS Secret。使用 HTTPS 时同步设置 publicUrl |
| identity.envSecret | 指向已存在的 Secret，键使用 ATLAS_ADMIN、LDAP_HOST、LDAP_BIND、OIDC_ISSUER、OIDC_CLIENT、OIDC_SECRET 或 AAD 对应变量 |
| cloud.live、cloud.gcpProject、cloud.awsProfile | Worker 默认身份开关、GCP 项目、AWS 配置名 |
| cloud.allowConnections | 允许管理员接入并启用独立云账号，默认 true。完全禁用云执行时同时设置 cloud.live 和 cloud.allowConnections 为 false |
| cloud.encryptionSecret | 已有 Secret 的名称，键为 ATLAS_CREDENTIAL_KEY，仅注入 cloud 和 worker。首次接入前设置，见[联建指南](../PROVISIONING.md) |
| cloud.envSecret、cloud.filesSecret | 前者以环境变量注入 Worker，后者以文件挂载 aws-credentials 和 gcp.json |
| kubernetes.kubeconfigSecret、kubernetes.clusters | 只为集群容器挂载名为 kubeconfig 的键并指定上下文映射 |
| resources、nodeSelector、tolerations | 分容器资源配置和节点调度 |

Secret 需存在于相同名称空间。请勿在 values 中直接写密码。容器默认不挂载 Kubernetes 服务账号令牌，也不会自动接管部署所在集群。Secret 更新后需重启对应 Pod。admin 密码仅在首次创建数据库时初始化。Helm 卸载时默认保留 Chart 创建的 PVC，重新安装时可用 `--set persistence.existingClaim=atlas-ops-data` 复用。删除名称空间会同时删除卷声明。

## 访问 Kubernetes 实例

以下命令以默认名称为例。若本机 9210 已被占用，把转发命令的 9210 改成 19210，并访问对应端口。

```sh
kubectl --context "$ATLAS_CONTEXT" -n "$ATLAS_NAMESPACE" get pod,pvc,svc
kubectl --context "$ATLAS_CONTEXT" -n "$ATLAS_NAMESPACE" exec deployment/atlas-ops -c iam -- cat /data/initial-password
kubectl --context "$ATLAS_CONTEXT" -n "$ATLAS_NAMESPACE" port-forward svc/atlas-ops 9210:http
```

如已设置初始密码或已修改 admin 密码，不会保留随机密码文件。查看故障可使用 `kubectl -n atlas-ops logs deploy/atlas-ops -c worker` 或 `docker compose logs worker`。升级前备份持久卷，另行备份 PostgreSQL 与 states 目录。

## 复现部署检查

```sh
helm lint deploy/helm/atlas-ops
helm template atlas-ops deploy/helm/atlas-ops > deploy/kubernetes/atlas-ops.yaml
helm package deploy/helm/atlas-ops --destination dist
.runtime/bin/python -m pytest -q tests/test_deployment.py
```

测试检查默认清单与 Chart 一致、Pod 安全设置、凭据隔离、持久卷及多服务编排。scripts/deploy_smoke.py 仅供全新隔离预览实例验收，在 IAM 容器内运行。create 模式写入一条预览记录、临时项目分组和个人首页，并验证并发修改冲突。check 模式在重启后核对记录、首页及分组版本，再删除该测试分组并确认资产仍在。还会执行 Linux 实际采样，验证敏感行过滤、重启持久化和机器停用。脚本不会打印密码。


## 中心状态后端与私网执行节点

部署模板默认开启 ATLAS_STATE_REQUIRED，真实云任务要求版本化 S3 桶和独立状态凭据。已接入的本地状态需离线迁移。VPC 内可用 deploy/vpc-worker/compose.yaml 或 deploy/vpc-worker/worker.yaml 单独运行中间件节点。详见[配置与迁移手册](../docs/06-workers.md)。
