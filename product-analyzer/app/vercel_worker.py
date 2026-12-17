import signal
import time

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
    try:
        seeded = seed_catalog()
        print(
            f"[worker] catálogo inicial: Amazon {seeded.get('amazon', 0)} | "
            f"AliExpress {seeded.get('aliexpress', 0)} | propios {seeded.get('personal', 0)}"
        )
    except Exception as exc:
        print(f"[worker] precarga omitida; el pipeline continuará: {type(exc).__name__}: {str(exc)[:180]}")
    _run("pipeline")
    _run("notifications")
    schedule.every(15).minutes.do(_run, "pipeline")
    schedule.every(1).minutes.do(_run, "notifications")
    print("[worker] pipeline cada 15 minutos; notificaciones cada minuto.")
    while not _stopping:
        schedule.run_pending()
        time.sleep(1)
    schedule.clear()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run_worker()
