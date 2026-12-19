import argparse
import os
import psycopg2

from init_db import _postgres_dsn, init_database

LOCK_KEYS = {"pipeline": 2026121701}


def _resolve_pipeline_runner():
    try:
        from main import run_pipeline as main_run_pipeline
        return main_run_pipeline
    except Exception:
        from pipeline import run_pipeline as core_run_pipeline
        return core_run_pipeline


def _allow_pooled() -> bool:
    return os.getenv("ALLOW_POOLED_MIGRATIONS", "").strip().lower() in {"1", "true", "yes", "on"}


def run_job(name: str, include_result: bool = False):
    if name not in LOCK_KEYS:
        raise ValueError("Trabajo desconocido.")

    allow_pooled = _allow_pooled()
    init_database(allow_pooled=allow_pooled)

    dsn = _postgres_dsn(allow_pooled=allow_pooled)
    connection = psycopg2.connect(dsn)
    lock_key = LOCK_KEYS[name]
    acquired = False
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s)", (lock_key,))
            row = cursor.fetchone()
            acquired = bool(row and row[0])
        connection.commit()

        if not acquired:
            print(f"[job:{name}] ya existe una ejecución activa; se omite esta instancia.")
            return {"status": "already_running"} if include_result else False

        run_pipeline = _resolve_pipeline_runner()
        result = run_pipeline()
        return {"status": "completed", "result": result} if include_result else True
    except Exception:
        try:
            connection.rollback()
        except Exception:
            pass
        raise
    finally:
        if acquired:
            try:
                connection.rollback()
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
                connection.commit()
            except Exception:
                try:
                    connection.rollback()
                except Exception:
                    pass
        connection.close()


def main():
    parser = argparse.ArgumentParser(description="Central scheduled catalog pipeline")
    parser.add_argument("job", choices=tuple(LOCK_KEYS))
    args = parser.parse_args()
    ok = run_job(args.job, include_result=False)
    raise SystemExit(0 if ok is not False else 0)


if __name__ == "__main__":
    main()
