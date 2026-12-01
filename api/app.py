"""FastAPI application factory for Pavlodar LeadHunter."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from api.routers import (
    categories_router,
    companies_router,
    dashboard_router,
    export_router,
    search_router,
    settings_router,
)
from config.settings import FRONTEND_DIST_DIR, get_settings
from database.connection import init_db
from services.logging_setup import setup_logging
from services.search_manager import search_manager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_logging()
    init_db()
    search_manager.recover_interrupted_sessions()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title="Pavlodar LeadHunter API",
        description="Локальная система поиска потенциальных клиентов на разработку сайтов в Павлодаре (Overture Maps Places + OpenStreetMap + аудит сайтов + CRM).",
        version="2.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/api/health", tags=["system"])
    def health() -> dict[str, object]:
        cfg = get_settings()
        return {
            "status": "ok",
            "app": "Pavlodar LeadHunter",
            "city": cfg.city_name,
            "sources": ["overture", "openstreetmap"],
            "api_key_required": False,
            "frontend_built": (FRONTEND_DIST_DIR / "index.html").exists(),
        }

    application.include_router(dashboard_router)
    application.include_router(search_router)
    application.include_router(companies_router)
    application.include_router(categories_router)
    application.include_router(settings_router)
    application.include_router(export_router)

    # Serve compiled React SPA if frontend/dist exists
    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.exists():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @application.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            return HTMLResponse(status_code=404, content="API route not found")

        index_file = FRONTEND_DIST_DIR / "index.html"
        if index_file.exists():
            candidate = FRONTEND_DIST_DIR / full_path
            if full_path and candidate.is_file() and FRONTEND_DIST_DIR.resolve() in candidate.resolve().parents:
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

        return HTMLResponse(
            status_code=200,
            content=(
                "<html><body style='background:#0f1117;color:#e5e7eb;font-family:sans-serif;padding:40px;'>"
                "<h2>Pavlodar LeadHunter — Backend запущен</h2>"
                "<p>Фронтенд ещё не собран. Выполните <code>cd frontend && npm install && npm run build</code> "
                "или откройте dev-сервер Vite на <code>http://localhost:5173</code>.</p>"
                "<p>Документация API доступна по адресу <a style='color:#a78bfa' href='/docs'>/docs</a>.</p>"
                "</body></html>"
            ),
        )

    return application


app = create_app()
