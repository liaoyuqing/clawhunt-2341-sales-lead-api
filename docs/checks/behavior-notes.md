docs/checks/behavior-notes.md — 关键行为与判定口径（AC1/AC4/AC5）

## 1. 自动回收剩余天数 days_to_recycle
- 参与回收：阶段属于 new/contacted/visited/intent，且 owner_id 非空。
- 回收时刻 = stage_entered_at + RECYCLE_WINDOW_DAYS(默认 7) 天。
- days_to_recycle = ceil(剩余时长 / 86400)，**精确到微秒的整数运算**（`remaining // timedelta(microseconds=1)` 后 `-(-us // 86_400_000_000)`），不经过 float 除法、也不先截断到秒；因此剩余 7 天整 = 7、7 天 + 1 微秒 = 8、不足 1 天 = 1、恰好到期 = 0、逾期 1.5 天 = -1。
- 不参与回收：公海线索（owner_id 为空），以及 contracting / signed / lost / closed_won / closed_lost，均返回 null。
- will_recycle_soon 筛选与同一口径：days_to_recycle <= RECYCLE_SOON_DAYS(默认 2)，SQL 侧用 stage_entered_at <= 当前时间 - 5 天。

## 2. PATCH 与撞单检测
- 只有 company_name / uscc / contact_mobile 出现在请求体且与现值不同时才调用撞单检测。
- 强冲突：返回 409，detail 里有 level=strong 与 matched_lead_ids；事务回滚，库里字段与原 updated_at 均不变。
- 弱冲突：返回 200，响应 duplicate_check=weak，照常落库并写 lead.update 操作日志。

## 3. 只读字段
- registered_at / owner_id / stage 不接收写入：出现在请求体（即使值为 null）即 422，整单拒绝，库里不变。

## 4. 身份与数据范围（S2-IAM 接口桩）
- 网关只透传 X-Session 会话令牌；服务端用 IAM_SESSION_SECRET 做 HMAC-SHA256 校验，缺密钥拒绝启动。
- 顾问带 X-Role / X-Permissions 等身份头无效；错签、改载荷、过期令牌一律 401。
- 数据范围：主管及以上看全量，顾问只看 owner_id 等于自己的线索；顾问传别人的 owner_id 返回 403，传自己允许。

## 5. 令牌载荷与安全模型（数据最小化取舍）
- 载荷字段固定 6 个：sub / org / site（内部 UUID）、role（三值枚举）、scope（self/site/org 子集，缺省 self）、exp。不含姓名、手机号、邮箱、身份证等个人信息，也不含企业名与业务数据。
- 载荷是 urlsafe base64 明文（非加密）：签名只保证完整性，机密性由“内部网络 + 网关终止 TLS”保证。逐字段授权在服务端判定，客户端改一字节即签名失配。
- 只认网关透传的 X-Session；X-User-Id / X-Role / X-Permissions 一律不读。密钥只从 IAM_SESSION_SECRET 读、无默认值、缺失即拒绝启动；1 小时过期。
- 取舍：改用引用式令牌（opaque + 服务端内省）可让载荷对客户端不可见，代价是每请求多一次内省调用与一个内省缓存；本单按参考实现保持自包含令牌。