#!/data/data/com.termux/files/usr/bin/bash
set -u

echo "=== 1. VERIFICACIÓN DE ENTORNO Y BINARIOS ==="
for cmd in python python3 node npm docker docker-compose git uvicorn pg_ctl; do
    if command -v "$cmd" >/dev/null 2>&1; then
        ver="$("$cmd" --version 2>&1 | head -n 1 || true)"
        echo "[OK] $cmd -> ${ver:-disponible}"
    else
        echo "[FALTA] $cmd no está instalado"
    fi
done

echo -e "\n=== 2. ESTRUCTURA Y CONFIGURACIÓN ==="
ls -la
if [ -f ".env" ]; then
    echo "[OK] Archivo .env encontrado"
elif [ -f ".env.example" ]; then
    echo "[ALERTA] No hay .env en la raíz; existe .env.example"
else
    echo "[ALERTA] No hay .env ni .env.example en la raíz"
fi

echo -e "\n=== 3. CONTENIDO DE APP/ Y TESTS/ ==="
for dir in app tests frontend headphones; do
    if [ -d "$dir" ]; then
        echo "--- $dir/ ---"
        ls -la "$dir"
    else
        echo "[INFO] No existe carpeta $dir/"
    fi
done

echo -e "\n=== 4. ESTADO DE DOCKER / SERVICIOS ==="
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    if docker compose version >/dev/null 2>&1; then
        docker compose ps
    elif command -v docker-compose >/dev/null 2>&1; then
        docker-compose ps
    fi
else
    echo "[INFO] Docker daemon no está corriendo (esperado en Termux sin root/proot)"
fi

echo -e "\n=== 5. PROCESOS ACTIVOS (PYTHON / NODE / DB) ==="
ps -ef 2>/dev/null || ps aux 2>/dev/null | grep -E "python|node|uvicorn|gunicorn|postgres" | grep -v grep || echo "Ningún servidor corriendo actualmente."
