# 报价单接口（S5-DOC-032）

会员空间平台的报价单接口：试算、创建、改稿、审批流转（提交/通过/驳回）、正式编号、标记发出、作废，以及过期定时任务。

- 栈：Python 3.11 / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（pgvector 实例，本单只需原生类型）/ Redis（可选，本单不依赖）
- 金额一律以「分」存整数；金额只由引擎计算，请求体中的任何金额字段都被忽略并记 `warn`
- 正式编号 `Q-{site_code}-{yyyyMM}-{4 位流水}`，按 site 与月份递增，由计数表行锁保证并发不重号

## 目录

```text
app/
  api/quotes.py             8 个 HTTP 接口
  services/quotes.py        业务逻辑（状态机、金额忽略、事件留痕）
  services/numbering.py     正式编号：计数表行锁
  engine/pricing.py         报价引擎（DOC-031 契约的本地实现）
  jobs/expire_quotes.py     过期定时任务
  models.py                 数据模型（统一业务字段）
  iam.py                    S2-IAM 接口桩（请求头模拟身份）
migrations/                 Alembic 迁移（含编号计数表）
tests/                      pytest 用例，逐条对应验收标准
docs/openapi.json           OpenAPI 描述（由应用导出）
docs/checks/                实跑日志（见 README 末尾证据表）
```

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/doc/quotes/preview` | 试算，返回 `total_fen` 与 `calc_trace`，不落库 |
| POST | `/api/doc/quotes` | 创建 draft，绑定当前已发布规则表的 `rule_set_id` / `rule_version` |
| PUT | `/api/doc/quotes/{id}` | 仅 draft 可改，改后重算 |
| POST | `/api/doc/quotes/{id}/submit` | 进入 `pending_approval`；规则表已发新版返回 409 `rule_outdated` |
| POST | `/api/doc/quotes/{id}/approve` | 审批通过并生成正式编号；创建人自审 403 |
| POST | `/api/doc/quotes/{id}/reject` | 驳回，原因必填 |
| POST | `/api/doc/quotes/{id}/mark-sent` | 线下发出后手动标记，系统不自动向外发送 |
| POST | `/api/doc/quotes/{id}/void` | 作废，原因必填 |

状态流转：`draft → pending_approval → approved → sent`，`pending_approval` 可到 `rejected`，任意非终态可到 `voided`，`approved` / `sent` 超期由定时任务转 `expired`。

## 环境变量

连接串只从环境变量读取，代码与仓库里不出现任何口令。

| 名称 | 必填 | 说明 |
| --- | --- | --- |
| `QUOTE_DATABASE_URL` | 是 | SQLAlchemy 连接串，口令放在 `<password>` 位置（URL 编码） |
| `QUOTE_TEST_DATABASE_URL` | 否 | pytest 用的 PostgreSQL 连接串；不设置则退回内存 SQLite |
| `QUOTE_REDIS_URL` | 否 | 缓存连接串，本单不依赖 |
| `QUOTE_DEFAULT_SITE_CODE` | 否 | 默认场地编码，缺省 `SITE-A` |
| `QUOTE_DEFAULT_VALID_DAYS` | 否 | 有效期天数，缺省 30 |
| `QUOTE_EXPIRY_INTERVAL_SECONDS` | 否 | 过期任务轮询间隔，缺省 600 |

## 运行

```bash
python -m venv .venv && .venv/Scripts/activate
pip install -r requirements-dev.txt

# 建表（唯一 DDL 来源）
set QUOTE_DATABASE_URL=postgresql+psycopg://postgres:<password>@<db-host>:5432/quote_service
alembic upgrade head

# 启动服务
uvicorn app.main:app --port 8080
# OpenAPI 文档：http://<host>:8080/docs
```

## 测试

```bash
# 真实 PostgreSQL 16 轨（全部 27 个用例，含并发编号与过期任务）
set QUOTE_TEST_DATABASE_URL=postgresql+psycopg://postgres:<password>@<db-host>:5432/quote_test
python -m pytest -q            # 期望 27 passed

# 无数据库时的快速自检（SQLite）：并发用例按设计跳过
set QUOTE_TEST_DATABASE_URL=
python -m pytest -q            # 期望 26 passed, 1 skipped
```

## 过期定时任务

```bash
# 一次性执行（建议由外部调度器周期调用）
python -m app.jobs.expire_quotes
# 常驻轮询
python -m app.jobs.expire_quotes --loop --interval 600
```

任务把 `valid_until` 早于当前时间、且状态为 `approved` / `sent` 的报价单置为 `expired`，并记录 `expired_at` 与事件留痕。

## 对接点（其他工单）

| 依赖 | 现状 | 对接方式 |
| --- | --- | --- |
| S5-DOC-031 报价引擎 | 本地规则表实现，契约一致 | 替换 `app/engine/pricing.py::calculate` |
| S2-IAM 身份与权限 | 请求头接口桩 | 替换 `app/iam.py::resolve_principal` |
| 调度器 | 外部调度 | 周期调用 `python -m app.jobs.expire_quotes` |

身份请求头：`X-Actor-Id`、`X-Actor-Roles`（逗号分隔，审批需 `doc.quote.approve`）、`X-Site-Id`、`X-Org-Id`。

## 证据（docs/checks）

| 文件 | 内容 |
| --- | --- |
| `pg16-version.log` | 数据库版本与迁移前后表清单 |
| `pg16-migrate-up.log` / `pg16-migrate-down.log` / `pg16-migrate-reup.log` | 迁移 up / down / up 三次实跑 |
| `pytest-pg16-full.log` | PostgreSQL 16 轨全量用例 |
| `pytest-sqlite-fallback.log` | 无数据库轨结果 |
| `ac1-concurrent-numbering.log` | AC1 并发编号 |
| `ac2-self-approval.log` | AC2 创建人自审 403 |
| `ac3-ignored-amount.log` | AC3 金额字段忽略与 warn 日志 |
| `ac4-expiry-job.log` | AC4 过期定时任务 |
| `ac-states.log` | AC × 状态项 × 期望 × 实测 |

测试与接口只用虚构数据，不含任何真实企业或个人身份信息。
