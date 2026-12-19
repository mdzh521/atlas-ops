# 私有化试点交付与恢复

## 交付单元

每个客户独占一个控制面、数据卷、密钥、域名、身份源、云执行身份、S3 状态空间、集群凭据及私网节点。项目分组供同一客户内部授权和导航使用。当前版本为单副本、共享信任域，升级需要维护窗口。暂不承诺共享多租户、计量计费、高可用或特定 SLA。

先用客户隔离的预览实例验证登录、权限、网络规划和任务审批。再经客户授权接入专用测试账号，按 [云验收矩阵](04-cloud-evidence.md) 分别记录创建、导入、计划、更新、失败回退和清理结果。每项记录版本、操作者、时间、变更单、脱敏证据、实际费用和遗留资源。切勿用预览结果代替云端成功。

## PostgreSQL 备份与恢复

当前版本按[PostgreSQL 手册](17-postgresql.md)进行逻辑转储和配套卷备份。

## 旧版 SQLite 离线加密备份与恢复演练

仅适用于迁移前的旧版数据。

使用项目 Python 3.12 环境和 requirements.txt。在加密文件系统工作，预留数据库、临时压缩文件和恢复副本的空间。脚本处理本地数据目录，不备份远端 S3 对象、外置密钥、.env、kubeconfig、私网节点或云上业务数据。这些须分开备份。备份密钥需单独托管，丢失后无法解密。

1. 冻结变更，暂停周期任务，排空云任务、扫描、部署和巡检，确认无正在验证的连接和计划应用。停所有写入方。Compose 可用 `docker compose stop` 后从停止的 IAM 容器用 `docker compose cp iam:/data/. ./offline-data` 复制到受限空目录。原生进程可直接使用 var。Kubernetes 先将 Deployment 缩至零，再由受控维护 Pod 读取 PVC。脚本会检查 Worker 文件锁、任务表和 SQLite 完整性，无法自行停止所有写入。
2. 以下示例在项目目录执行，密钥文件只生成一次。实际使用时迁至独立的密钥保管位置。在本机进程环境可将 offline-data 改为 var。

```sh
umask 077
mkdir -p private/recovery
.runtime/bin/python -c 'import secrets; open("private/recovery/backup.key","xb").write(secrets.token_bytes(32))'
.runtime/bin/python -m scripts.snapshot backup offline-data private/recovery/customer.atlas --key-file private/recovery/backup.key
.runtime/bin/python -m scripts.snapshot restore private/recovery/customer.atlas private/recovery/recovered --key-file private/recovery/backup.key
```

3. 备份采用 AES-256-GCM，跳过插件缓存、.terraform 和 worker.lock。恢复只写入不存在的目录，先验证密文，再检查数据库并清空会话和未完成登录流程。使用可信来源，按客户制度清理临时明文副本。只在网络隔离、禁止云和集群出口的恢复环境演练，核对用户、资产、机器、历史日志、事件、审计和 Terraform 状态绑定。恢复的凭据和节点令牌可能仍有效。避免两个实例同时连接同一后端，切换前应轮换凭据并重新计划。恢复目录归属须匹配运行用户，容器默认 UID/GID 10001。
4. 记录最近可恢复时间和实测耗时。回滚时先停新版，使用原镜像、配置和配套数据副本。核对云端变更和 S3 状态版本。数据库回退不会撤销云资源变更。

## 正式发布前的验收条件

| 范围 | 交付证据 |
|---|---|
| 客户隔离 | 独立部署清单和凭据边界，越权反例、管理员回收、审计导出与异地留存实测 |
| 入口与身份 | TLS、接入限流、最小授权、真实 LDAP 或 OIDC / Entra 登录和离职禁用演练 |
| 运行可靠性 | 客户目标容量持续压测、日志增长、磁盘满、断网、重启、备份恢复和更新回滚记录 |
| 真实资源 | 三云沙箱、客户 Kubernetes、systemd 主机、跨 VPC Worker、告警响应和日志隐私验收 |
| 分发与支持 | 复核 Terraform、Provider、基础镜像、组件及依赖的分发许可，生成对应版本的软件清单与镜像扫描报告，明确客户支持窗口、升级和退出流程 |

[整体验收报告](../ACCEPTANCE.md) 只表示记录环境中已运行的测试。正式销售前逐条完成上述面向客户的验收，并限定合同支持范围。

