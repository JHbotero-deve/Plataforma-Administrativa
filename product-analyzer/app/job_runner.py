import argparse
import psycopg2

from init_db import _postgres_dsn, init_database
from main import run_pipeline
from store_notifications import process_pending_notifications

LOCK_KEYS = {"pipeline": 2026121701, "notifications": 2026121702}


def run_job(name: str) -> bool:
    if name not in LOCK_KEYS:
        raise ValueError("Trabajo desconocido.")
    init_database()
    connection = psycopg2.connect(_postgres_dsn())
    lock_key = LOCK_KEYS[name]
    acquired = False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", (lock_key,))
            acquired = bool(cursor.fetchone()[0])
        if not acquired:
            print(f"[job:{name}] ya existe una ejecución activa; se omite esta instancia.")
            return False
        if name == "pipeline":
            run_pipeline()
        else:
            result = process_pending_notifications(limit=100)
            print(
                "[job:notifications] "
                f"sent={result.get('delivered', 0)} failed={result.get('failed', 0)}"
            )
        return True
    finally:
        if acquired:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
            finally:
                connection.close()
        else:
            connection.close()


def main():
    parser = argparse.ArgumentParser(description="Central scheduled jobs")
    parser.add_argument("job", choices=tuple(LOCK_KEYS))
    args = parser.parse_args()
    run_job(args.job)


if __name__ == "__main__":
    main()
