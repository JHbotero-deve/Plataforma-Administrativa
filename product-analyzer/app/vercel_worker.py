import signal
import time
from concurrent.futures import ThreadPoolExecutor

import schedule

from init_db import init_database
from job_runner import run_job
from seed_catalog import seed_catalog

_stopping = False


def _log(message: str) -> None:
    print(message, flush=True)


def _stop(signum, frame):
    global _stopping
    _stopping = True
    _log(f"[worker] señal {signum}; cierre ordenado solicitado.")


def _run(name: str):
    try:
        completed = run_job(name)
        status = "ejecución completada." if completed else "ejecución omitida por bloqueo activo."
        _log(f"[worker:{name}] {status}")
    except Exception as exc:
        _log(f"[worker:{name}] error: {type(exc).__name__}: {str(exc)[:180]}")


def _dispatch(executor, active, name: str):
    if _stopping:
        return
    current = active.get(name)
    if current is not None and not current.done():
        _log(f"[worker:{name}] ya hay una ejecución activa; se omite el nuevo ciclo.")
        return
    active[name] = executor.submit(_run, name)


def _wait_for_database():
    while not _stopping:
        try:
            init_database()
            return
        except Exception as exc:
            _log(f"[worker] Neon no disponible; reintento en 30 s: {type(exc).__name__}")
            if _stopping:
                return
            time.sleep(30)


def run_worker():
    global _stopping
    _stopping = False
    schedule.clear()
    _wait_for_database()
    if _stopping:
        schedule.clear()
        return

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="central")
    active = {}
    try:
        schedule.every(15).minutes.do(_dispatch, executor, active, "pipeline")
        try:
            raw_seeded = seed_catalog()
            seeded = raw_seeded if isinstance(raw_seeded, dict) else {}
            _log(
                f"[worker] catálogo inicial: Amazon {seeded.get('amazon', 0)} | "
                f"AliExpress {seeded.get('aliexpress', 0)}"
            )
        except Exception as exc:
            _log(f"[worker] precarga omitida; el pipeline continuará: {type(exc).__name__}: {str(exc)[:180]}")

        _dispatch(executor, active, "pipeline")
        _log("[worker] pipeline de catálogo cada 15 minutos; ejecución independiente.")
        while not _stopping:
            schedule.run_pending()
            time.sleep(1)
    finally:
        schedule.clear()
        shutdown = getattr(executor, "shutdown", None)
        if callable(shutdown):
            shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run_worker()