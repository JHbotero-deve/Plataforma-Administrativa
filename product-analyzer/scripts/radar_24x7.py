import json
import os
import sys
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = BASE_DIR / "app"
for p in (str(BASE_DIR), str(APP_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

DEFAULT_SECTIONS = [
    "tecnologia", "hogar", "ropa", "calzado", "accesorios", "moda",
    "deportes", "belleza", "bienestar", "juguetes", "oficina",
]

def load_sections() -> list[str]:
    seed = BASE_DIR / "seed_sections.json"
    if seed.exists():
        try:
            data = json.loads(seed.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                names = [str(x.get("slug") or x.get("name") or "").strip().lower() for x in data if isinstance(x, dict)]
                names = [n for n in names if n]
                if names:
                    return names
        except Exception:
            pass
    return DEFAULT_SECTIONS

def post_batch_if_configured(items: list[dict]) -> dict | None:
    base_url = (os.getenv("CENTRAL_API_BASE_URL") or os.getenv("CENTRAL_API_URL") or "").rstrip("/")
    api_key = (os.getenv("CENTRAL_INGEST_API_KEY") or "").strip()
    if not base_url or not api_key or not items:
        return None
    url = f"{base_url}/api/v1/products/import-cli/batch"
    payload = json.dumps({"items": items[:50]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Central-Ingest-Key": api_key,
        },
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))

def notify_telegram(text: str) -> None:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_ALERT_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "HTML"}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as exc:
        print(f"[radar] aviso telegram falló: {exc}")

def run_cycle(target_per_store: int = 25) -> None:
    from discount_harvester import harvest_discounted_products
    sections = load_sections()
    print(f"[radar] inicio ciclo | secciones={len(sections)} | target_tienda={target_per_store}")
    res = harvest_discounted_products(min_per_store=target_per_store)
    amz = res.get("amazon", {}) if isinstance(res, dict) else {}
    ali = res.get("aliexpress", {}) if isinstance(res, dict) else {}
    summary = (
        f"<b>Radar 24/7 — Ciclo completado</b>\n"
        f"• Amazon: enc={amz.get('found', 0)} | pub={amz.get('published', 0)}\n"
        f"• AliExpress: enc={ali.get('found', 0)} | pub={ali.get('published', 0)}"
    )
    print(summary.replace("<b>", "").replace("</b>", "").replace("\n", " | "))
    notify_telegram(summary)

def main() -> None:
    interval_sec = int(os.getenv("RADAR_INTERVAL_SECONDS", "900"))
    target_per_store = int(os.getenv("RADAR_TARGET_PER_STORE", "25"))
    once = "--once" in sys.argv
    while True:
        try:
            run_cycle(target_per_store=target_per_store)
        except Exception as exc:
            print(f"[radar] error en ciclo: {exc}")
        if once:
            break
        time.sleep(max(interval_sec, 60))

if __name__ == "__main__":
    main()
