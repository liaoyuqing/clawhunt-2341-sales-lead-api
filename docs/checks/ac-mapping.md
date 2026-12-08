# AC × 用例 × 证据 对照表（pid 2341）

证据文件均在仓库 `docs/checks/` 下：`pytest-round4.log`（全量 109 passed，含逐模块计数与 junit 统计）、`pytest-days-to-recycle.log`、`pytest-strong-conflict.log`、`pytest-delete-patch.log`（定向输出）、`ac-live.log`（真实 PG16 上的接口实测）、`behavior-notes.md`（判定口径）、`alembic.log`、`pg-facts.log`、`cleanup.log`。

## AC1 每个筛选条件至少 1 个用例

| 筛选参数 | 用例 | 断言要点 |
| --- | --- | --- |
| `stage`（多选） | `tests/test_leads_list.py::test_filter_stage_multi_select[3 组]` | 单值/双值/高压阶段组合各命中预期公司集合 |
| `stage` 非法值 | `test_filter_stage_invalid_value_422` | 未知阶段 422 |
| `source_channel` | `test_filter_source_channel[event/inbound_form]` | 精确匹配 |
| `owner_id`（主管） | `test_filter_owner_id_supervisor` | 只返回该负责人名下 |
| `owner_id`（顾问越权） | `test_filter_owner_id_consultant_forbidden` | 403「owner_id 仅主管及以上可用」 |
| `owner_id`（顾问传自己） | `test_filter_owner_id_consultant_self_allowed` | 200，等价于自己的数据范围 |
| `intent_space_type` | `test_filter_intent_space_type` | 场地意向类型匹配 |
| `registered_at` 区间 | `test_filter_registered_at_range` / `test_filter_registered_from_only` | 闭区间 + 单边 |
| `last_follow_up_at` 区间 | `test_filter_last_follow_up_range` | 闭区间，NULL 不命中 |
| `will_recycle_soon` | `test_filter_will_recycle_soon` / `..._excludes_overdue` / `..._false_by_default` | 0 ≤ 剩余天数 ≤ 2 命中（剩 2 天命中、剩 3 天不命中、已逾期 -2 天不命中） |
| `keyword` | `test_filter_keyword[星海/苏黎/管理]` | 企业名 + 负责人三处模糊匹配 |
| 组合筛选 | `test_filter_combined` | 多条件 AND |
| 数据范围（换角色结果集变化） | `test_scope_role_switch_changes_result_set` / `test_scope_consultant_sees_only_own` / `test_scope_org_isolation` / `test_missing_identity_401` | 顾问 3 条 ⊂ 主管 6 条；跨组织不可见；无身份 401 |
| 排序 | `test_sort_registered_at_both_orders[2]` / `test_sort_stage_both_orders[2]` / `test_sort_last_follow_up_asc_nulls_last` / `test_sort_last_follow_up_desc` / `test_sort_invalid_field_422` | 升/降序完全匹配；NULLS LAST；非法字段 422 |
| 分页 | `test_pagination_slices` / `test_page_zero_422` | 页码切片无重叠、total_pages 正确 |
| `days_to_recycle` | `test_days_to_recycle_boundaries[8 组：remaining-2-days / remaining-3-days / just-under-6-days / under-1-day-ceil-to-1 / contracting-null / closed-won-null / closed-lost-null / pool-null]` / `test_days_to_recycle_contracting_and_pool_in_list` / `test_recycle_pure_function_edges` | 剩 2 天=2、剩 3 天=3、不足 1 天=1；contracting、closed_won、closed_lost、公海均为 null |
| `days_to_recycle` 微秒边界 | `tests/test_recycle_precision.py`（19 条：7 天整 / 7 天 + 1 微秒 / 7 天 - 1 微秒 / 3 天 / 2 天 / 不足 1 天 / 恰好到期 / 逾期 0.5 天 / 逾期 1.5 天 / 五种非回收阶段 / 无归属人） | 精确微秒向上取整：7 天整=7、7 天+1 微秒=8、7 天-1 微秒=7、逾期 0.5 天=0、逾期 1.5 天=-1；旧实现按 `int(total_seconds())` 截断会在 7 天+1 微秒处少算 1 天，`test_days_to_recycle_sub_second_no_longer_truncated` 即为该回归 |

## AC2 PATCH 改 registered_at 或 stage 返回 422

| 用例 | 断言 |
| --- | --- |
| `test_patch_registered_at_422` | 422，loc 指向 registered_at |
| `test_patch_stage_422` | 422 |
| `test_patch_owner_id_422` | 422（工单同款约束） |
| `test_patch_does_not_accept_stage_even_if_null` | 传 null 也 422 |
| `test_patch_immutable_alongside_valid_field_422` | 与合法字段同传仍 422，且不落库 |
| `test_patch_unknown_field_422` | ② 多余字段 422（extra=forbid）：任何未声明的键（含拼错字段名）整单拒绝 |
| `test_patch_empty_body_422` / `test_patch_invalid_mobile_422` | 空体、手机号格式错均 422 |
| `test_patch_strong_conflict_409_rolls_back` | 409 且事务回滚：另一会话读回 company_name / contact_name / updated_at 均未变、无操作日志 |
| `test_patch_strong_conflict_keeps_lead_visible_in_list` | 强冲突后列表仍返回原企业名 |
| `test_patch_weak_conflict_allows_update` | 弱冲突 200，duplicate_check=weak，字段落库 |
| `test_patch_change_name_triggers_duplicate_check_no_conflict` / `test_patch_uscc_triggers_check` / `test_patch_non_duplicate_field_skips_check` | 仅三个字段触发检测 |
| `test_patch_other_consultant_404` / `test_patch_writes_operation_log` / `test_patch_without_change_keeps_updated_at` | 数据范围生效、写操作日志、无变化不改 updated_at |

## AC3 顾问 DELETE 403；主管删除后 deleted_at 不为空

| 用例 | 断言 |
| --- | --- |
| `test_delete_by_consultant_403` | 403 且数据库 deleted_at 仍为空 |
| `test_delete_by_consultant_403`（实现口径） | 路由 `response_model=DeleteLeadResponse`、`return DeleteLeadResponse(**svc.delete_lead(...))`；403 响应体无 deleted_at，独立会话读回 deleted_at 仍为 NULL，且无 `lead.delete` 操作日志 |
| `test_delete_by_supervisor_sets_deleted_at` | 200，物理行仍在、deleted_at 非空 |
| `test_delete_by_site_owner_allowed` | 会所负责人可删 |
| `test_delete_writes_operation_log` | operation_logs.action=lead.delete，payload.soft_delete=true |
| `test_deleted_lead_hidden_from_list_and_detail` | 删除后列表不含、详情 404、重复删除 404 |
| `test_delete_unknown_404` / `test_delete_without_identity_401` / `test_updated_at_refreshed_on_delete` | 边界 |

## 身份与数据范围（S2-IAM 接口桩，lead 预检整改项 A）

| 用例 | 断言 |
| --- | --- |
| `test_client_role_header_is_ignored` | 顾问带 `X-Role: supervisor`、`X-Permissions`、改 `X-User-Id` 后删线索仍 403，库里未删除 |
| `test_forged_session_rejected` | 换密钥签发的令牌 401「会话令牌签名校验失败」 |
| `test_expired_session_rejected` | 过期令牌 401 |
| `test_tampered_payload_rejected` | 改载荷沿用旧签名 401 |
| `test_app_refuses_to_start_without_secret` | 无 `IAM_SESSION_SECRET` 时 `create_app()` 抛 `SessionSecretMissing` |
| `test_openapi_declares_session_token_auth` | OpenAPI 声明 `SessionToken`（apiKey，header `X-Session`），无任何身份头参数 |

## AC4 page_size=101 返回 422

| 用例 | 断言 |
| --- | --- |
| `tests/test_leads_list.py::test_page_size_101_422` | 422，loc 末位为 page_size |
| `test_page_size_max_100_ok` | 100 正常返回 |
| `tests/test_openapi.py::test_openapi_page_size_bound_documented` | OpenAPI 里写明了 le=100 约束 |

## 其他交付物校验

- `tests/test_openapi.py::test_openapi_has_four_lead_operations`：四操作均在 OpenAPI 中。
- `tests/test_openapi.py::test_exported_openapi_matches_runtime`：仓库内 `docs/openapi.json` 与运行时 `/openapi.json` 一致。复现：`python -m app.scripts.export_openapi` 后工作区无改动；CI 用 `python docs/checks/check_openapi_sync.py` 把运行期渲染结果与仓库内产物逐字节比较（产物 29566 字节，本次改动后重导出零漂移），防止导出产物与代码漂移。
- `tests/test_lead_detail.py`：详情字段、阶段停留时长（3 天 2 小时 → stay_days=3、stay_hours=74~75）、最近 5 条跟进倒序、归属日志。
- `tests/test_duplicate_local.py`：默认撞单检测实现（2 字段命中 strong、1 字段 weak、排除自身）与依赖可替换。
- `docs/checks/run_offline_checks.py`：离线自检（不需要数据库/外网），36 条 CHECK 全 PASS，末行 `TOTAL=36 FAILED=0`、退出码 0；CI 在 pytest 之前独立执行。

## 离线自检覆盖（不连库）

- `docs/checks/run_offline_checks.py` 共 58 条：回收天数 9 条微秒边界 + 非回收阶段/null + 旧实现回归、IAM 契约（伪造/过期/篡改/越界/签名带 `=` 填充/非规范尾位/TTL 超长）、以及全部筛选的 SQL 编译断言（`_apply_filters()` 的 SELECT 按 PG 方言带字面量编译后逐条比对 WHERE 片段，will_recycle_soon 断言两条时间边界）。
