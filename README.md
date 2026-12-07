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

完整 OpenAPI 见 `docs/openapi.json`（`python -m app.scripts.export_openapi` 重新导出；导出文件与运行时 `/openapi.json` 一致，有用例 `test_exported_openapi_matches_runtime` 与 CI `git diff --exit-code` 双重守护）。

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

## 身份与数据范围（S2-IAM 接口桩）

`app/iam.py` 是本单对 S2-IAM 的接口桩，默认真实读请求头：

| 请求头 | 含义 |
| --- | --- |
| `X-User-Id` | 当前用户 UUID（必填，缺失 401） |
| `X-Role` | `consultant` / `supervisor` / `site_owner` |
| `X-Org-Id`、`X-Site-Id` | 组织与会所 |
| `X-Permissions` | 数据范围，逗号分隔：`self` / `site` / `org` |

数据范围语义：`supervisor`、`site_owner` 看全组织；`consultant` 只看 `owner_id = 当前用户` 的线索。
**真实对接点**：把 `app/iam.py::header_principal` 换成调用 S2-IAM 的 token 解析接口，或在应用启动时
`app.dependency_overrides[get_current_principal] = <S2-IAM 依赖>`；下游 `require_data_scope()`、`lead_base_select()` 与全部路由不用改。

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

复现 OpenAPI 产物（改了路由或模型之后必须先重导，否则 `test_exported_openapi_matches_runtime` 会失败）：

```bash
python -m app.scripts.export_openapi
git diff --exit-code docs/openapi.json
```

`.github/workflows/ci.yml` 在 PostgreSQL 16 服务容器上依次执行 `alembic upgrade head`、重导 OpenAPI 并用 `git diff --exit-code docs/openapi.json` 卡住漂移、`pytest -q`。

本机实测：`81 passed, 1 warning in 300.92s`（原始输出见 `docs/checks/pytest-verbose.log`）。

## 证据

| 文件 | 内容 |
| --- | --- |
| `docs/openapi.json` | 导出的 OpenAPI 描述（30324 字节，与运行时逐字节一致，由 `python -m app.scripts.export_openapi` 生成） |
| `docs/checks/ac-mapping.md` | 每条 AC → 用例 → 断言 对照表 |
| `docs/checks/pytest-verbose.log` | pytest 全量输出 |
| `docs/checks/ac-live.log` | 在真实 PostgreSQL 16 上跑 `alembic upgrade head` 后逐条 AC 的 HTTP 实测 |
| `docs/checks/alembic.log`、`docs/checks/pg-facts.log` | 迁移输出、数据库版本与表列核对 |
| `docs/checks/cleanup.log` | 用完后本工单表的清理核对（`docs/checks/check_tables.sql` 为同口径 SQL） |
| `docs/checks/*.py` | 生成上述日志的可执行脚本（只读环境变量里的连接串） |

## 数据

所有样例数据（企业名、联系人、手机号、统一社会信用代码）均为虚构，不含任何真实个人或企业信息。
