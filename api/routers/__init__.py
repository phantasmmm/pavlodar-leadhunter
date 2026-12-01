from api.routers.categories import router as categories_router
from api.routers.companies import router as companies_router
from api.routers.dashboard import router as dashboard_router
from api.routers.export import router as export_router
from api.routers.search import router as search_router
from api.routers.settings import router as settings_router

__all__ = [
    "dashboard_router",
    "search_router",
    "companies_router",
    "categories_router",
    "settings_router",
    "export_router",
]
