#!/data/data/com.termux/files/usr/bin/bash
set -e

BASE_DIR="$HOME/Plataforma-Administrativa/product-analyzer"

# 1. Asegurar PostgreSQL activo en Termux
if command -v pg_ctl >/dev/null 2>&1 && [ -d "$PREFIX/var/lib/postgresql" ]; then
    if ! pg_ctl -D "$PREFIX/var/lib/postgresql" status >/dev/null 2>&1; then
        pg_ctl -D "$PREFIX/var/lib/postgresql" -l "$PREFIX/var/lib/postgresql/logfile" start
    fi
fi

# 2. Detener instancias previas del bot y del worker
pkill -9 -f "telegram_alert|app/main.py" 2>/dev/null || true
sleep 1

cd "$BASE_DIR"

# 3. Levantar Bot de Telegram con sitecustomize y variables de entorno
nohup env PYTHONPATH=app python -u -c 'from dotenv import load_dotenv; load_dotenv(".env"); load_dotenv("../.env"); import sitecustomize; from telegram_alert import run_bot; run_bot()' > telegram_bot.log 2>&1 &
disown

# 4. Levantar Worker periódico (harvester cada 15 min + limpieza de ofertas <40%)
nohup env PYTHONPATH=app python -u -c 'from dotenv import load_dotenv; load_dotenv(".env"); load_dotenv("../.env"); import sitecustomize, runpy; runpy.run_path("app/main.py", run_name="__main__")' > worker.log 2>&1 &
disown

sleep 2

# 5. Verificar ambos procesos activos
if pgrep -af "telegram_alert" >/dev/null && pgrep -af "app/main.py" >/dev/null; then
    echo "[OK] Bot de Telegram y Worker activos en segundo plano:"
    pgrep -af "telegram_alert|app/main.py"
else
    echo "[ERROR] Alguno de los servicios no arrancó. Revisando logs:"
    tail -n 20 telegram_bot.log worker.log 2>/dev/null || true
    exit 1
fi
