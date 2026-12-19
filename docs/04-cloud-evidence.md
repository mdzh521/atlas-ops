# 三云产品验收矩阵

[返回规划](01-project-plan.md) · [本地验收结果](../ACCEPTANCE.md)

每个产品使用两个测试对象。对象 A 由平台创建并回读，修改一个可逆字段后验证差异与同步。对象 B 由外部预建，记录导入前后快照并核对首次计划。确认测试对象归属后清理并记录结果。模拟结果只进入本地报告。

每格通过时填写脱敏证据链接，附测试日期、版本、区域、操作人、计划摘要、实际结果和关联任务号。失败标明原因及复测记录。禁止附带访问密钥、完整状态文件或明文密码。

[网络基座](05-network.md) 为三云 VPC 的组合交付模式。以下三行单独记录组合验证，不增加目录产品数。

| 云 | 产品 | 资源类型 | 创建回读 | 存量纳管 | 变更同步 | 清理核对 |
|---|---|---|---|---|---|---|
| AWS | 网络基座 | VPC、IGW、NAT、路由、S3 端点 | 待测 | 仅单项 | 待测 | 待测 |
| 阿里云 | 网络基座 | VPC、交换机、SNAT、OSS | 待测 | 仅单项 | 待测 | 待测 |
| GCP | 网络基座 | VPC、Router、NAT、私有服务访问 | 待测 | 仅单项 | 待测 | 待测 |
| ali | 云数据库 RDS | alicloud_db_instance | 待测 | 待测 | 待测 | 待测 |
| ali | ACK 控制面 | alicloud_cs_managed_kubernetes | 待测 | 待测 | 待测 | 待测 |
| ali | ACK 节点池 | alicloud_cs_kubernetes_node_pool | 待测 | 待测 | 待测 | 待测 |
| ali | CLB | alicloud_slb_load_balancer | 待测 | 待测 | 待测 | 待测 |
| ali | CLB 监听器 | alicloud_slb_listener | 待测 | 待测 | 待测 | 待测 |
| ali | 专有网络 VPC | alicloud_vpc | 待测 | 待测 | 待测 | 待测 |
| ali | 交换机 vSwitch | alicloud_vswitch | 待测 | 待测 | 待测 | 待测 |
| ali | ECS | alicloud_instance | 待测 | 待测 | 待测 | 待测 |
| aws | RDS | aws_db_instance | 待测 | 待测 | 待测 | 待测 |
| aws | EKS 控制面 | aws_eks_cluster | 待测 | 待测 | 待测 | 待测 |
| aws | EKS 托管节点组 | aws_eks_node_group | 待测 | 待测 | 待测 | 待测 |
| aws | ALB / NLB | aws_lb | 待测 | 待测 | 待测 | 待测 |
| aws | ALB / NLB 监听器 | aws_lb_listener | 待测 | 待测 | 待测 | 待测 |
| aws | 目标组 | aws_lb_target_group | 待测 | 待测 | 待测 | 待测 |
| aws | VPC | aws_vpc | 待测 | 待测 | 待测 | 待测 |
| aws | Subnet | aws_subnet | 待测 | 待测 | 待测 | 待测 |
| aws | EC2 | aws_instance | 待测 | 待测 | 待测 | 待测 |
| gcp | Cloud SQL | google_sql_database_instance | 待测 | 待测 | 待测 | 待测 |
| gcp | GKE Standard | google_container_cluster | 待测 | 待测 | 待测 | 待测 |
| gcp | 内部直通网络负载均衡转发规则 | google_compute_forwarding_rule | 待测 | 待测 | 待测 | 待测 |
| gcp | 区域后端服务 | google_compute_region_backend_service | 待测 | 待测 | 待测 | 待测 |
| gcp | VPC Network | google_compute_network | 待测 | 待测 | 待测 | 待测 |
| gcp | Subnetwork | google_compute_subnetwork | 待测 | 待测 | 待测 | 待测 |
| gcp | Compute Engine | google_compute_instance | 待测 | 待测 | 待测 | 待测 |
