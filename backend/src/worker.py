import logging
from pathlib import Path
from threading import Event, Thread
from time import sleep

from src.config.settings import ARTIFACTS, PURGE_INTERVAL_SECONDS, cache, engine
from src.services.domain import solve
from src.services.workflow import claim, finish, purge_due

HEARTBEAT = Path(ARTIFACTS) / 'worker-heartbeat'


def heartbeat(stop):
    while not stop.is_set():
        HEARTBEAT.touch()
        stop.wait(2)


def _purge_sweep():
    """清理扫描。失败仅记录日志，下轮自动重试，保证中断后可恢复。"""
    try:
        purged = purge_due()
        if purged:
            logging.info('Purged withdrawn cases: %s', purged)
    except Exception:
        logging.exception('Purge sweep failure')


def work():
    HEARTBEAT.unlink(missing_ok=True)
    idle = 0
    _purge_sweep()
    while True:
        try:
            job = claim()
            HEARTBEAT.touch()
            if not job:
                cache.brpop('worker:wake', timeout=1)
                idle += 1
                if idle >= PURGE_INTERVAL_SECONDS:
                    _purge_sweep()
                    idle = 0
                continue
            idle = 0
            run_id, token, payload = job
            stop = Event()
            thread = Thread(target=heartbeat, args=(stop,), daemon=True)
            thread.start()
            try:
                result = solve(payload, engine)
                finish(run_id, token, result=result)
            except (ValueError, KeyError, TypeError) as exc:
                finish(run_id, token, error=str(exc)[:500])
            except Exception:
                logging.exception('Domain run failed: %s', run_id)
                finish(run_id, token, error='后台执行失败，请检查输入或查看 worker 日志。')
            finally:
                stop.set()
                thread.join()
                # 每个执行收尾后顺手清理到期批次，加快撤下后的回收。
                _purge_sweep()
        except Exception:
            logging.exception('Worker loop failure')
            sleep(2)


if __name__ == '__main__':
    work()
