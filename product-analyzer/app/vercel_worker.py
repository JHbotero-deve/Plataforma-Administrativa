import signal
import time
from concurrent.futures import ThreadPoolExecutor

import schedule

from init_db import init_database
from job_runner import run_job
from seed_catalog import seed_catalog

_stopping = False


def _stop(signum, frame):
    global _stopping
    _stopping = True
    print(f"[worker] señal {signum}; cierre ordenado solicitado.")


def _run(name: str):
    try:
        completed = run_job(name)
        print(f"[worker:{name}] " + ("ejecución completada." if completed else "ejecución omitida por bloqueo activo."))
    except Exception as exc:
        print(f"[worker:{name}] error: {type(exc).__name__}: {str(exc)[:180]}")


def _dispatch(executor, active, name: str):
    current = active.get(name)
    if current is not None and not current.done():
        print(f"[worker:{name}] ya hay una ejecución activa; se omite el nuevo ciclo.")
        return
    active[name] = executor.submit(_run, name)


def _wait_for_database():
    while True:
        try:
            init_database()
            return
        except Exception as exc:
            print(f"[worker] Neon no disponible; reintento en 30 s: {type(exc).__name__}")
            time.sleep(30)


def run_worker():
    global _stopping
    _stopping = False
    schedule.clear()
    _wait_for_database()
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="central") as executor:
        active = {}
        schedule.every(15).minutes.do(_dispatch, executor, active, "pipeline")
        schedule.every(1).minutes.do(_dispatch, executor, active, "notifications")
        schedule.every(2).hours.do(_dispatch, executor, active, "discovery")
        _dispatch(executor, active, "notifications")
        try:
            seeded = seed_catalog()
            print(
                f"[worker] catálogo inicial: Amazon {seeded.get('amazon', 0)} | "
                f"AliExpress {seeded.get('aliexpress', 0)} | propios {seeded.get('personal', 0)}"
            )
        except Exception as exc:
            print(f"[worker] precarga omitida; el pipeline continuará: {type(exc).__name__}: {str(exc)[:180]}")
        _dispatch(executor, active, "pipeline")
        print("[worker] pipeline cada 15 minutos; notificaciones cada minuto; descubrimiento e inyección cada 2 horas; ejecución independiente.")
        while not _stopping:
            schedule.run_pending()
            time.sleep(1)
    schedule.clear()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run_worker()
