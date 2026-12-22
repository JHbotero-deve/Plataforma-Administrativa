import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit

import psycopg2

SQL_DIR = Path(__file__).resolve().parent / "sql"
MIGRATION_LOCK_KEY = 20261216


def _postgres_dsn(*, allow_pooled: bool = False) -> str:
    db_url = (os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("DATABASE_URL") or "").strip()
    if not db_url:
        raise RuntimeError("DATABASE_URL es obligatoria; configura la conexión directa de Neon.")

    for prefix in ("postgresql+psycopg://", "postgres+psycopg://"):
        if db_url.startswith(prefix):
            db_url = "postgresql://" + db_url[len(prefix):]
            break

    parsed = urlsplit(db_url)
    if not parsed.scheme.startswith("postgres") or not parsed.hostname:
        raise RuntimeError("DATABASE_URL debe ser una URL PostgreSQL válida.")
    if parsed.hostname.lower() in {"un_host_publico", "localhost_placeholder"} or ":puerto" in db_url:
        raise RuntimeError("DATABASE_URL contiene un host o puerto de ejemplo.")
    if "-pooler" in parsed.hostname.lower() and not allow_pooled:
        raise RuntimeError(
            "Las migraciones requieren el endpoint directo de Neon (DATABASE_URL_UNPOOLED), sin -pooler."
        )
    return db_url


def _discover_migrations():
    if not SQL_DIR.exists():
        raise RuntimeError(f"No existe el directorio de migraciones SQL: {SQL_DIR}")

    migrations = []
    versions = set()
    for path in sorted(SQL_DIR.glob("[0-9][0-9][0-9]_*.sql")):
        version = int(path.name.split("_", 1)[0])
        if version in versions:
            raise RuntimeError(f"Versión de migración duplicada: {version}")
        versions.add(version)
        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        migrations.append((version, path.name, sql, checksum))
    return migrations


def init_database(*, allow_pooled: bool = False):
    env_allow_pooled = os.getenv("ALLOW_POOLED_MIGRATIONS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    dsn = _postgres_dsn(allow_pooled=allow_pooled or env_allow_pooled)
    migrations = _discover_migrations()

    conn = psycopg2.connect(dsn)
    locked = False
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
        locked = True

        with conn.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    filename TEXT NOT NULL,
                    checksum CHAR(64) NOT NULL,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
        conn.commit()

        for version, filename, sql, checksum in migrations:
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT checksum FROM schema_migrations WHERE version = %s",
                    (version,),
                )
                applied = cursor.fetchone()
                if applied:
                    if (applied[0] or "").strip() != checksum:
                        raise RuntimeError(
                            f"La migración {filename} cambió después de aplicarse; "
                            "se detuvo la inicialización."
                        )
                    continue
                print(f"Ejecutando migración {filename}...")
                cursor.execute(sql)
                cursor.execute(
                    "INSERT INTO schema_migrations (version, filename, checksum) VALUES (%s, %s, %s)",
                    (version, filename, checksum),
                )
            conn.commit()

        print("Migraciones de PostgreSQL completadas.")
    except Exception:
        conn.rollback()
        raise
    finally:
        if locked:
            try:
                conn.rollback()
                with conn.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
                conn.commit()
            except Exception:
                conn.rollback()
        conn.close()


if __name__ == "__main__":
    init_database()
