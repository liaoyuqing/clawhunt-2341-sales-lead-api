docs/checks/behavior-notes.md — 关键行为与判定口径（AC1/AC4/AC5）

## 1. 自动回收剩余天数 days_to_recycle
- 参与回收：阶段属于 new/contacted/visited/intent，且 owner_id 非空。
- 回收时刻 = stage_entered_at + RECYCLE_WINDOW_DAYS(默认 7) 天。
- days_to_recycle = ceil(剩余时长 / 86400)，**精确到微秒的整数运算**（`remaining // timedelta(microseconds=1)` 后 `-(-us // 86_400_000_000)`），不经过 float 除法、也不先截断到秒；因此剩余 7 天整 = 7、7 天 + 1 微秒 = 8、不足 1 天 = 1、恰好到期 = 0、逾期 1.5 天 = -1。
- 不参与回收：公海线索（owner_id 为空），以及 contracting / signed / lost / closed_won / closed_lost，均返回 null。
- will_recycle_soon 筛选与同一口径：0 <= days_to_recycle <= RECYCLE_SOON_DAYS(默认 2)，即「尚未到期、且未来 2 天内到期」。SQL 侧按 ceil 语义写两侧边界：stage_entered_at > 当前时间 - (窗口 + 1) 天 且 stage_entered_at <= 当前时间 - (窗口 - 阈值) 天（默认 7/2 即 > now-8 天 且 <= now-5 天）。逾期未回收的行 days_to_recycle 为负数，详情与列表照常返回负数，但不被判为「即将到期」。

## 2. PATCH 与撞单检测
- 只有 company_name / uscc / contact_mobile 出现在请求体且与现值不同时才调用撞单检测。
- 强冲突：返回 409，detail 里有 level=strong 与 matched_lead_ids；事务回滚，库里字段与原 updated_at 均不变。
- 弱冲突：返回 200，响应 duplicate_check=weak，照常落库并写 lead.update 操作日志。

## 3. 只读字段与 422 的两类来源
- ① 只读字段 422（工单要求）：registered_at / owner_id / stage 不接收写入，出现在请求体（即使值为 null）即 422，整单拒绝，库里不变。
- ② 多余字段 422（本单自选、更严）：`extra='forbid'` 让请求体里任何未声明的键（含拼错的 company_name）也 422，避免客户端拼错字段被静默丢值；工单只要求 ①，②不影响 ①。用例：`test_patch_immutable_alongside_valid_field_422`（①）、`test_patch_unknown_field_422`（②）。

## 4. 身份与数据范围（S2-IAM 接口桩）
- 网关只透传 X-Session 会话令牌；服务端用 IAM_SESSION_SECRET 做 HMAC-SHA256 校验，缺密钥拒绝启动。
- 顾问带 X-Role / X-Permissions 等身份头无效；错签、改载荷、过期令牌一律 401。
- 数据范围：主管及以上看全量，顾问只看 owner_id 等于自己的线索；顾问传别人的 owner_id 返回 403，传自己允许。

## 5. 令牌载荷与安全模型（数据最小化取舍）
- 载荷字段固定 6 个：sub / org / site（内部 UUID）、role（三值枚举）、scope（self/site/org 子集，缺省 self）、exp。不含姓名、手机号、邮箱、身份证等个人信息，也不含企业名与业务数据。
- 载荷是 urlsafe base64 明文（非加密）：签名只保证完整性，机密性由“内部网络 + 网关终止 TLS”保证。逐字段授权在服务端判定，客户端改一字节即签名失配。
- 只认网关透传的 X-Session；X-User-Id / X-Role / X-Permissions 一律不读。密钥只从 IAM_SESSION_SECRET 读、无默认值、缺失即拒绝启动；1 小时过期。
- 取舍：改用引用式令牌（opaque + 服务端内省）可让载荷对客户端不可见，代价是每请求多一次内省调用与一个内省缓存；本单按参考实现保持自包含令牌。

## 6. 离线自检（可复现性）

- `tests/conftest.py` 是模块级 skip：没有 `TEST_DATABASE_URL` 时整包跳过，离线环境无法验证逻辑。为此新增 `docs/checks/run_offline_checks.py`：只 import `app.recycle` / `app.domain` / `app.iam`，不连数据库、不起服务、不访问外网。
- 跑法：仓库根目录 `python docs/checks/run_offline_checks.py`。逐条打印 `[PASS]/[FAIL] 名称 | EXPECTED=.. ACTUAL=..`，末行 `OFFLINE CHECKS TOTAL=36 FAILED=0`；失败退出码 1，全过退出码 0。
- 覆盖：回收天数 9 个微秒边界（7 天整 / 7 天+1µs / 7 天-1µs / 3 天 / 2 天 / 不足 1 天 / 到期 / 逾期 0.5 天 / 逾期 1.5 天）、公海与 contracting/signed/closed_lost 恒 null、旧实现 `int(total_seconds())` 在 7 天+1µs 处少算 1 天的回归对照；IAM 契约（6 字段载荷、伪造/过期/篡改/缺 exp/role 越界/scope 越界/sub 非 UUID 均 401、缺密钥 `SessionSecretMissing`、X-Role/X-User-Id/X-Permissions 不被当身份）。
- CI 在 `alembic upgrade head` 与 `pytest` 之前独立跑该步骤，因此没有数据库也能先跑通这一步。

## 7. 配置来源

- 令牌有效期上限由 `IAM_SESSION_TTL_SECONDS` 控制（缺省 3600 秒），`exp - now > TTL` 的令牌一律 401（离线自检有 3 条断言）。
- 所有运行参数与密钥只从环境变量读取，不读配置文件、不落库：`IAM_SESSION_SECRET`（必填，缺失即拒绝启动）、`DATABASE_URL` / `TEST_DATABASE_URL`、`RECYCLE_WINDOW_DAYS`（默认 7，回收窗口天数）、`RECYCLE_SOON_DAYS`（默认 2，will_recycle_soon 阈值天数）。
- `.env.example` 列出全部键；`app/settings.py` 只有这两个运行参数，均在 `Settings.from_env()` 里从环境变量读取，无其它硬编码运行参数。

## owner_id 的两种合规读法

工单写「owner_id（仅主管及以上可用）」。默认实现把「不可用」表达为显式 403（`OWNER_FILTER_FORBIDDEN_MODE=403`），避免顾问靠响应差异探测他人归属；若买方希望「可用性」体现为不返回数据，设 `OWNER_FILTER_FORBIDDEN_MODE=empty`，同一处判据改为 200 + 空集（`items=[]`、`total=0`），数据范围层与角色层分工不变。两条路径各有用例：`test_filter_owner_id_consultant_forbidden`、`test_filter_owner_id_consultant_other_empty_when_mode_empty`；非法取值启动即 `ValueError`。
