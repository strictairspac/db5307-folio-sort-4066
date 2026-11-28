# 结构升级

`src/models/tables.py` 定义关系结构。应用启动时先执行 `schema.create_all` 创建缺失的表，
再调用 `src/models/migrate.py` 的 `upgrade(engine)` 做幂等结构升级。

## 版本

1. 初始版本：`accounts`、`business_cases`、`business_runs`、`business_evidence`、`audit_events`。
2. 清退与下载凭据：
   - `business_cases` 增加 `lifecycle`（active/withdrawn）、`withdrawn_at`、`purge_after` 列及索引；
   - 新增 `download_credentials` 表，保存下载凭据的哈希、归属顺序单、状态与到期时间。

`upgrade` 通过方言自省只补缺失列、缺失表与缺失索引，可重复执行；升级中断后再次启动会
从当前结构继续，不会重复建列。生产对接独立 PostgreSQL 前，建议把这套轻量迁移替换为带
版本号的正式迁移工具（如 Alembic）。
