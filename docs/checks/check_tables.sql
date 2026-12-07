-- 清理后核对：本工单创建的表应全部不存在（在测试库执行）
select tablename from pg_tables where schemaname = 'public' and tablename like 'sales\_%';
