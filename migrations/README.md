# 迁移说明

数据库 schema 由 Alembic 建立，迁移目录是唯一的 DDL 来源：

- `0001_quote_tables.py`：报价单、规则表、操作留痕表；
- `0002_quote_number_counter.py`：编号计数表（并发不重号的关键表，含行锁说明）。

升级：

```bash
alembic upgrade head
```

回滚：

```bash
alembic downgrade -1
```

连接串从环境变量 `QUOTE_DATABASE_URL` 读取，见 `migrations/env.py`。