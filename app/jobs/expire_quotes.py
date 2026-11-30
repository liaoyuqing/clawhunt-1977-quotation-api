"""过期定时任务。

把超过 valid_until 的 approved / sent 报价单置为 expired。
可以用三种方式触发：
  1. python -m app.jobs.expire_quotes      一次性执行（运维/CI 用）
  2. python -m app.jobs.expire_quotes --loop  常驻，按环境变量间隔轮询
  3. 由外部调度器（如 k8s CronJob、systemd timer）周期性调用方式 1

生产接入点：S2 平台自带的调度器调用方式 1 即可，无需在应用内嵌调度器。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

from app.db import get_session_factory
from app.services import quotes as quote_service

logger = logging.getLogger("app.jobs.expire")


def run_once() -> dict:
    session = get_session_factory()()
    try:
        report = quote_service.expire_overdue_quotes(session)
        session.commit()
        return report
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="报价单过期定时任务")
    parser.add_argument("--loop", action="store_true", help="常驻轮询模式")
    parser.add_argument("--interval", type=int, default=int(os.environ.get("QUOTE_EXPIRY_INTERVAL_SECONDS", "600")), help="轮询间隔秒数")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if not args.loop:
        report = run_once()
        print(json.dumps(report, ensure_ascii=False, default=str))
        return 0

    while True:
        report = run_once()
        logger.info("过期任务执行完成 expired=%s scanned=%s", report["expired"], report["scanned"])
        time.sleep(max(10, args.interval))


if __name__ == "__main__":
    sys.exit(main())
