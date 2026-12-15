#!/data/data/com.termux/files/usr/bin/bash
set -e

BASE_DIR="$HOME/Plataforma-Administrativa/product-analyzer"

# 1. Asegurar PostgreSQL activo en Termux
if command -v pg_ctl >/dev/null 2>&1 && [ -d "$PREFIX/var/lib/postgresql" ]; then
  if ! pg_ctl -D "$PREFIX/var/lib/postgresql" status >/dev/null 2>&1; then
    pg_ctl -D "$PREFIX/var/lib/postgresql" -l "$PREFIX/var/lib/postgresql/logfile" start
  fi
fi

# 2. Detener instancias previas del bot, worker, uvicorn y cloudflared
pkill -9 -f "telegram_alert|app/main.py|uvicorn.run|cloudflared tunnel" 2>/dev/null || true
sleep 1

cd "$BASE_DIR"

# 3. Levantar Bot de Telegram con sitecustomize y variables de entorno
nohup env PYTHONPATH=app python -u -c 'from dotenv import load_dotenv; load_dotenv(".env"); load_dotenv("../.env"); import sitecustomize; from telegram_alert import run_bot; run_bot()' > telegram_bot.log 2>&1 &
disown

# 4. Levantar Worker periódico (harvester cada 15 min + limpieza de ofertas <40%)
nohup env PYTHONPATH=app python -u -c 'from dotenv import load_dotenv; load_dotenv(".env"); load_dotenv("../.env"); import sitecustomize, runpy; runpy.run_path("app/main.py", run_name="__main__")' > worker.log 2>&1 &
disown

# 5. Levantar API FastAPI (uvicorn) en 127.0.0.1:8000
nohup env PYTHONPATH=app python -u -c 'from dotenv import load_dotenv; load_dotenv(".env"); load_dotenv("../.env"); import sitecustomize, uvicorn; uvicorn.run("api:app", host="127.0.0.1", port=8000, log_level="info")' > uvicorn.log 2>&1 &
disown

# 6. Levantar túnel Cloudflare apuntando a 127.0.0.1:8000
if command -v cloudflared >/dev/null 2>&1; then
  nohup cloudflared tunnel --url http://127.0.0.1:8000 > cloudflared.log 2>&1 &
  disown
fi

sleep 3

# 7. Verificar procesos activos
if pgrep -af "telegram_alert" >/dev/null && pgrep -af "app/main.py" >/dev/null && pgrep -af "uvicorn.run" >/dev/null; then
  echo "[OK] Bot, Worker y Uvicorn activos en segundo plano:"
  pgrep -af "telegram_alert|app/main.py|uvicorn.run|cloudflared tunnel" || true
  curl -s --max-time 5 http://127.0.0.1:8000/api/v1/health && echo ""
else
  echo "[ERROR] Algún servicio no arrancó. Revisando logs:"
  tail -n 20 telegram_bot.log worker.log uvicorn.log cloudflared.log 2>/dev/null || true
  exit 1
fi
