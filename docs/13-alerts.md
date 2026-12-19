# 机器告警通知

管理员打开「机器管理 → 告警投递」，检查配置状态、等待数、失败数和最近 100 条记录。统计覆盖整个实例，不受当前页面项目筛选影响。未启用时仍会产生站内事件，不积压历史通知。

## 启用

单实例使用一个接收端，覆盖全部项目。请仅使用获准接收所有项目机器信息的内部 HTTPS 地址。地址应使用可信证书，不能带用户信息或 URL 片段。不要在地址中加入凭据。接收端应支持下方 JSON 和签名协议。聊天机器人通常需要独立的格式转换服务。

- 原生进程或 Compose 在受限的 .env 中设置 ATLAS_ALERT_URL 和 ATLAS_ALERT_KEY。密钥至少 32 字节，建议使用密钥管理器生成的随机十六进制文本。签名使用该文本的 UTF-8 字节。原生进程需重启，Compose 运行 `docker compose up -d --wait operations` 使配置生效。
- Helm 在同一命名空间建立包含这两个同名键的 Secret，设置 `--set alertSecret=atlas-alert` 指定 Secret 名称。原生 YAML 可运行 `helm template atlas-ops deploy/helm/atlas-ops --set alertSecret=atlas-alert > private/atlas-alert.yaml` 生成清单。只给 operations 容器注入两个键。Secret 更新后重建 Pod。
- 两项均为空时关闭，配置不完整时显示无效。禁用或更换地址后，旧目标的待发记录暂停，恢复原地址后可继续发送。恢复备份前隔离网络，避免历史消息重复送达。当前只对机器事件发送通知，不包含云任务、Pod 及中间件巡检告警。

## 接收协议

使用 HTTPS POST，Content-Type 为 application/json。请求体含 id、incident、phase、at、started、kind、title、machine、name、project、environment、cloud。时间为 Unix 秒。消息不含采集令牌、原始日志或认领意见。

| phase | 意义 |
|---|---|
| opened | 首次触发，持续超限不会逐次通知 |
| resolved | 判定条件解除，包括调整阈值后解除 |
| closed | 轮换令牌或停用机器导致管理关闭，不能视作故障恢复 |

接收端读取原始请求体再验签。以下为 Python 示例，headers 应支持 HTTP 头大小写不敏感查询，raw 为原始字节。验签成功后再解析 JSON。对 Idempotency-Key 持久化去重，同一条消息返回 2xx 即可。请保持时钟同步。

```python
import hashlib
import hmac
import time

def valid(headers, raw, key):
    ts = headers.get("X-Atlas-Timestamp", "")
    if not (ts.isascii() and ts.isdigit() and len(ts) <= 12):
        return False
    if abs(time.time() - int(ts)) > 300:
        return False
    expected = hmac.new(key.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    signature = headers.get("X-Atlas-Signature", "")
    return signature.isascii() and hmac.compare_digest(expected, signature)
```

## 投递保障与排障

事件与待发记录在同一数据库事务写入。后台串行发送，网络请求不持有数据库事务。单次总时限 8 秒，不跟随重定向。2xx 表示接收端已接收，不能保证后续人员已读。网络异常和其他状态码依次延迟 15、60、300、900 秒重试，正常情况下总计最多 5 次。进程中断后，未确认记录在领取满 30 秒后可重新领取，投递可能重复。相同事件的后续通知等待前一条成功或最终失败，接收端可能只收到恢复通知。

记录按 30 天清理，包含失败和暂停项。最终失败后不自动补发，管理员需核对接收端、证书、签名和网络，并从机器详情确认当前事件。通知故障不影响核心服务就绪。验证时使用隔离测试主机触发一条事件，检查接收端签名、去重和恢复消息，再按客户变更流程启用。

