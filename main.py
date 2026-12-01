"""One-command launcher for Pavlodar LeadHunter.

Usage:
    python main.py
    python main.py --port 8000 --no-browser
"""

from __future__ import annotations

import argparse
import shutil
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from config.settings import BASE_DIR, ENV_FILE, FRONTEND_DIST_DIR, get_settings
from database.connection import init_db
from services.logging_setup import setup_logging


def _ensure_env_file() -> None:
    if not ENV_FILE.exists():
        example = BASE_DIR / ".env.example"
        if example.exists():
            shutil.copyfile(example, ENV_FILE)


def _open_browser_when_ready(url: str) -> None:
    health_url = f"{url.rstrip('/')}/api/health"
    for _ in range(40):
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def parse_args() -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Pavlodar LeadHunter — поиск потенциальных клиентов в Павлодаре (Overture Maps + OpenStreetMap)"
    )
    parser.add_argument("--host", default=settings.app_host, help="Хост сервера (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=settings.app_port, help="Порт сервера (по умолчанию 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Не открывать браузер автоматически")
    parser.add_argument("--reload", action="store_true", help="Включить автоперезагрузку для разработки")
    return parser.parse_args()


def main() -> None:
    _ensure_env_file()
    setup_logging()
    init_db()

    args = parse_args()
    settings = get_settings()
    url = f"http://{args.host}:{args.port}"

    print("=" * 68)
    print("  Pavlodar LeadHunter — Overture Maps Places + OpenStreetMap (ODbL)")
    print("=" * 68)
    print(f"  Веб-панель:   {url}")
    print(f"  Swagger API:  {url}/docs")
    print(f"  База данных:  {settings.database_url}")
    print("  Источники:    Overture Maps Places (DuckDB) + OpenStreetMap (бесплатно)")
    if not (FRONTEND_DIST_DIR / "index.html").exists():
        print("  [!] Фронтенд не собран (frontend/dist отсутствует). Соберите его: cd frontend && npm install && npm run build")
    print("=" * 68)

    should_open = (not args.no_browser) and settings.app_open_browser
    if should_open:
        thread = threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True)
        thread.start()

    uvicorn.run(
        "api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
