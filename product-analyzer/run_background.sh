#!/data/data/com.termux/files/usr/bin/bash
set -e

if ! pg_ctl -D $PREFIX/var/lib/postgresql status &> /dev/null; then
    pg_ctl -D $PREFIX/var/lib/postgresql -l $PREFIX/var/lib/postgresql/logfile start
fi

pkill -f "telegram_alert" || true

cd ~/Plataforma-Administrativa/product-analyzer/app
nohup python -u -c "from dotenv import load_dotenv; load_dotenv('../.env'); from telegram_alert import run_bot; run_bot()" > ../bot.log 2>&1 &
disown

sleep 2
ps aux | grep telegram_alert | grep -v grep && echo "[OK] Bot activo en segundo plano." || cat ../bot.log
