#!/data/data/com.termux/files/usr/bin/bash
set -e

echo "=== 1. VERIFICACIÓN DE ENTORNO Y BINARIOS ==="
for cmd in python python3 node npm docker docker-compose git; do
    if command -v $cmd &> /dev/null; then
        echo "[OK] $cmd -> $($cmd --version 2>&1 | head -n 1)"
    else
        echo "[FALTA] $cmd no está instalado"
    fi
done

echo -e "\n=== 2. ESTRUCTURA Y CONFIGURACIÓN ==="
ls -la
if [ -f ".env" ]; then
    echo "[OK] Archivo .env encontrado"
else
    echo "[ALERTA] No hay archivo .env en la raíz (revisa si existe .env.example)"
fi

echo -e "\n=== 3. CONTENIDO DE APP/ Y TESTS/ ==="
ls -la app/ tests/ 2>/dev/null || echo "[ALERTA] Faltan carpetas app/ o tests/"

echo -e "\n=== 4. ESTADO DE DOCKER / SERVICIOS ==="
if command -v docker &> /dev/null && docker info &> /dev/null; then
    docker compose ps || docker-compose ps
else
    echo "[INFO] Docker daemon no está corriendo (normal en Termux sin root/proot)"
fi

echo -e "\n=== 5. PROCESOS ACTIVOS (PYTHON / NODE) ==="
ps aux | grep -E "python|node|uvicorn|gunicorn" | grep -v grep || echo "Ningún servidor corriendo actualmente."
