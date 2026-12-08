# clawhunt-2341-sales-lead-api

会员空间平台 · 招商业务员工作台 v1：线索列表、详情、编辑、删除四个接口（pid 2341 / S3-SALES-006）。

- 栈：Python 3.11+ / FastAPI / Pydantic v2 / SQLAlchemy 2 / Alembic / PostgreSQL 16
- 业务表统一审计列：`id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）
- 配置与数据库连接只从环境变量读取，仓库内不含任何凭据

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/sales/leads` | 列表：筛选 stage(多选)/source_channel/owner_id/intent_space_type/registered_at 区间/last_follow_up_at 区间/will_recycle_soon/keyword；排序 registered_at/last_follow_up_at/stage 升降序；分页 page/page_size(≤100) |
| GET | `/api/sales/leads/{id}` | 详情：线索字段 + 当前阶段与停留时长 + 最近 5 条跟进 + 归属日志 |
| PATCH | `/api/sales/leads/{id}` | 编辑：改 company_name/uscc/contact_mobile 时重跑撞单检测，强冲突 409；registered_at/owner_id/stage 传入即 422 |
| DELETE | `/api/sales/leads/{id}` | 删除：仅主管与会所负责人（顾问 403），软删除 + 操作日志 |

PATCH 的 422 分两类：①**只读字段 422**——`registered_at` / `owner_id` / `stage` 任一键出现在请求体即整单 422（工单点名要求）；②**多余字段 422**——`extra='forbid'` 让请求体里任何未声明的键（含拼错的 `company_name`）也 422（本单自选的更严策略，挡住客户端拼错字段被静默丢值，不影响 ①）。用例：`test_patch_immutable_alongside_valid_field_422`（①）、`test_patch_unknown_field_422`（②）。

完整 OpenAPI 见 `docs/openapi.json`（`python -m app.scripts.export_openapi docs/openapi.json` 重新导出，导出的文件与运行时 `/openapi.json` 一致，有用例守护）。

## 运行

```bash
python -m venv .venv
pip install -r requirements.txt
# 连接串只从环境变量读；示例中的口令自行替换
set DATABASE_URL=postgresql+psycopg://postgres:<password>@<db-host>:<db-port>/<db-name>
alembic upgrade head
uvicorn app.main:app --port 8080
```

预期输出：`alembic upgrade head` 打印 `Running upgrade  -> 0001_sales_leads`；`uvicorn` 打印 `Application startup complete`；
浏览器或 curl 访问 `/api/sales/leads` 时需带身份请求头（见下），否则 401。

`alembic.ini` 的 `sqlalchemy.url` 留空，连接串只从 `DATABASE_URL` 读取（见 `alembic/env.py`），必须带 `+psycopg` 驱动。

运行参数与密钥**全部**来自环境变量，不读配置文件、不落库：`IAM_SESSION_SECRET`（必填，缺失即拒绝启动）、`DATABASE_URL` / `TEST_DATABASE_URL`、`RECYCLE_WINDOW_DAYS`（默认 7，自动回收窗口天数）、`RECYCLE_SOON_DAYS`（默认 2，`will_recycle_soon` 阈值天数）、`IAM_SESSION_TTL_SECONDS`（默认 3600，令牌最长有效期，超长令牌 401）、`OWNER_FILTER_FORBIDDEN_MODE`（默认 `403`；设 `empty` 时顾问传他人 `owner_id` 返回 200 空集）。`.env.example` 列出全部键。

## 身份与数据范围（S2-IAM 接口桩）

`app/iam.py` 既是接口桩也是本工单的默认实现，**只认网关透传的 `X-Session` 令牌**：

| 请求头 | 含义 |
| --- | --- |
| `X-Session` | 网关签发的会话令牌，格式 `v1.载荷.签名`（载荷与签名均为 urlsafe base64 无填充；签名 = HMAC-SHA256(载荷, IAM_SESSION_SECRET)） |

`X-User-Id` / `X-Role` / `X-Permissions` 这类可被客户端自填的头**一个都不读**：角色、组织、会所、数据范围全部取自验签后的载荷。
任何一步不合规都返回 401 而不静默放宽——令牌段数不对、签名不符、`exp` 缺失或已过期、`role` 不在 `ROLE_RANK` 内、`scope` 越出 `{self, site, org}`、`sub`/`org`/`site` 不是合法 UUID。

密钥只从环境变量 `IAM_SESSION_SECRET` 读取，**未设置时抛 `SessionSecretMissing` 拒绝启动**，不设任何默认值，避免弱密钥悄悄生效。

数据范围语义：`supervisor`、`site_owner` 看全组织；`consultant` 只看 `owner_id = 当前用户` 的线索。

测试令牌由 `tests/conftest.py::make_session(user_id, role, org_id=..., site_id=..., scope=("org","site","self"), ttl=3600)` 现签，与运行期同一套算法：

```python
token = make_session(SUPERVISOR, "supervisor")
client.get("/api/sales/leads", headers={"X-Session": token})
```

**真实对接点**：把 `app/iam.py::session_principal` 换成调用 S2-IAM 的 token 解析接口，或在应用启动时
`app.dependency_overrides[get_current_principal] = <S2-IAM 依赖>`；下游 `require_data_scope()`、`lead_base_select()` 与全部路由不用改。

### 安全模型（令牌内容、信任边界与部署要求）

- **载荷只含内部标识与枚举**：`X-Session` 的载荷是 6 个字段的 JSON——`sub`（用户 UUID）、`org`（组织 UUID）、`site`（会所 UUID）、`role`（`consultant`/`supervisor`/`site_owner` 三值枚举）、`scope`（`self`/`site`/`org` 子集，缺省按最小权限 `self` 处理）、`exp`（过期时间戳）。**不含姓名、手机号、邮箱、身份证等任何个人信息**，也不含企业名称与业务数据；三个 UUID 均为服务内部主键，离开本系统没有含义。
- **只做完整性保护，不做机密性承诺**：载荷是 urlsafe base64（非加密），持有令牌的人可读出上述字段。这是有意的取舍——JWT 类令牌的通用做法是“签名保完整性、TLS 保传输机密性”，因此本服务不把载荷当秘密，也不在载荷放任何敏感字段；逐字段的授权判断全部在服务端完成，客户端改不动任何一个字节（改一个字节签名即失配）。
- **HMAC-SHA256 签名**：签名 = HMAC-SHA256(载荷, `IAM_SESSION_SECRET`)，用 `hmac.compare_digest` 做常量时间比较；密钥只从环境变量读、无默认值，缺失即拒绝启动。
- **只信网关**：服务只读 `X-Session` 一个头，且假定该头由网关在验签后透传；`X-User-Id`/`X-Role`/`X-Permissions` 等客户端可自填的头一律不读（`grep -rniE "x-user-id|x-role" app/` 无命中）。角色、组织、会所、数据范围全部来自验签载荷。
- **短有效期**：令牌 1 小时过期，`exp` 缺失、非整数、已过期均 401；过期后必须回网关重新签发。
- **部署要求**：本服务必须部署在内部网络（只允许网关访问，不直接暴露公网），TLS 在网关终止；`IAM_SESSION_SECRET` 只经密钥管理注入，不进仓库、不进日志、不进镜像层。令牌本身不落库、不写审计日志。
- **演进**：与真实 S2-IAM 联调时补 `iss`/`aud` 校验；如需“载荷对客户端也不可见”，可换成网关侧的引用式令牌（opaque token + 服务端内省），代价是每次请求多一跳校验——本单按参考实现保持自包含令牌，把该取舍写在 `docs/checks/behavior-notes.md`。

## 其他工单的对接点

- **撞单检测（S3-SALES 撞单服务）**：`app/clients/duplicate_detection.py` 定义 `DuplicateDetectorBase` 协议；
  默认实现 `LocalDuplicateDetector` 在同组织未删除线索里比对统一社会信用代码 / 手机号 / 企业名（命中≥2 项为 strong，1 项为 weak）。
  换成真实服务只需覆盖 `app.deps.get_detector` 依赖，签名为 `check(session, org_id=..., exclude_lead_id=..., probe=DuplicateProbe(...))`。
- **自动回收任务（S3-SALES 公海回收）**：`app/recycle.py` 给出本单口径的纯函数——签约前阶段且有归属人的线索在
  `RECYCLE_WINDOW_DAYS`（默认 7）天无跟进即回收；本单只负责计算返回值，不负责执行回收。参数可用环境变量覆盖。
- 跟进记录（`sales_lead_follow_ups`）与归属日志（`sales_lead_ownership_logs`）由其他工单写入，本单只读。

## 测试

用例只连真实 PostgreSQL 16：`tests/conftest.py` 只读 `TEST_DATABASE_URL`，未设置则整包 skip 并打印原因，
绝不会回落 SQLite 让用例变绿。测试会在库里建表、跑 `alembic upgrade head`，结束后清空数据；请指向独立的测试库（不要指向生产库或其他工单正在使用的 schema）。

```bash
set TEST_DATABASE_URL=postgresql+psycopg://postgres:<password>@<db-host>:<db-port>/<db-name>
python -m pytest -v
```

在真实 PostgreSQL 16.16 上实测：`109 passed in 117.18s`（按模块 5 / 13 / 6 / 17 / 45 / 4 / 19；较上一版多 1 条，为 `tests/test_leads_list.py` 里把 owner_id 的「角色能力层」与「数据范围层」一起断言的用例），原始输出见 `docs/checks/pytest-round4.log` 与 `docs/checks/pytest-delete-patch.log`；IAM 契约自检 `python docs/checks/run_iam_checks.py` 打印 `IAM CHECKS 8/8 OK`，输出见 `docs/checks/iam-checks.log`。

### 离线自检（不需要数据库、不访问外网）

```bash
python docs/checks/run_offline_checks.py
```

只 import `app.recycle` / `app.domain` / `app.iam`，不连 PostgreSQL、不起 HTTP 服务、不访问外网；逐条打印 CHECK 名称与 EXPECTED/ACTUAL，末行 `OFFLINE CHECKS TOTAL=63 FAILED=0`，退出码 0（任一失败退出码 1）。覆盖 `days_to_recycle` 的 9 个微秒边界 + 4 个非回收阶段/公海 + 旧实现 `int(total_seconds())` 截断回归，以及 IAM 契约：缺 `IAM_SESSION_SECRET` 抛 `SessionSecretMissing`、伪造/过期/篡改令牌一律 401、`X-Role`/`X-User-Id`/`X-Permissions` 不被当作身份。输出见 `docs/checks/offline-checks.log`。

## CI

`.github/workflows/ci.yml` 起一个一次性的 `postgres:16` 服务容器（job 跑在 `python:3.11` 容器内，连接串用 service label 主机名 `postgres:5432`，不做端口映射），依次跑 IAM 契约自检、**离线自检**（`run_offline_checks.py`，不碰数据库，放在迁移与 pytest 之前）、`alembic upgrade head`、`python docs/checks/check_openapi_sync.py`（运行期渲染与仓库内 `docs/openapi.json` 逐字节比较，漂移即失败）、`pytest -q`。**不依赖任何仓库 secret**，任何人都能复跑。段位数字见仓库 Actions 页。

## 证据

| 文件 | 内容 |
| --- | --- |
| `docs/openapi.json` | 导出的 OpenAPI 3.1 描述 |
| `docs/checks/ac-mapping.md` | 每条 AC → 用例 → 断言 对照表 |
| `docs/checks/pytest-round5.log` | pytest 全量输出（116 passed，逐模块计数 + junit 统计） |
| `docs/checks/pytest-delete-patch.log`、`pytest-days-to-recycle.log`、`pytest-strong-conflict.log` | 定向子集输出（`-k`） |
| `docs/checks/ac-live.log` | 在真实 PostgreSQL 16 上跑 `alembic upgrade head` 后逐条 AC 的 HTTP 实测 |
| `docs/checks/alembic.log`、`docs/checks/pg-facts.log` | 迁移输出、数据库版本与表列核对 |
| `docs/checks/cleanup.log` | 用完后本工单表的清理核对（`docs/checks/check_tables.sql` 为同口径 SQL） |
| `docs/checks/iam-checks.log` | `session_principal` 的 8 条契约自检输出（不需要数据库） |
| `docs/checks/offline-checks.log` | 离线自检输出（不连库/不联网）：63 条 PASS，末行 `TOTAL=63 FAILED=0` |
| `docs/checks/*.py` | 生成上述日志的可执行脚本（只读环境变量里的连接串） |

## 数据

所有样例数据（企业名、联系人、手机号、统一社会信用代码）均为虚构，不含任何真实个人或企业信息。
