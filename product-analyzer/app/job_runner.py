import argparse
import psycopg2

from init_db import _postgres_dsn, init_database
from main import run_pipeline

LOCK_KEYS = {"pipeline": 2026121701}


def run_job(name: str, include_result: bool = False):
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
            return {"status": "already_running"} if include_result else False
        result = run_pipeline()
        return {"status": "completed", "result": result} if include_result else True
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
    parser = argparse.ArgumentParser(description="Central scheduled catalog pipeline")
    parser.add_argument("job", choices=tuple(LOCK_KEYS))
    args = parser.parse_args()
    run_job(args.job)


if __name__ == "__main__":
    main()
