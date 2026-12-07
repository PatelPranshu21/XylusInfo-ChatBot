from backend.api.websites import router as websites_router
from backend.api.ingestion import router as ingestion_router
from backend.api.widget import router as widget_router
from backend.api.chat import router as chat_router
from backend.api.customers import router as customers_router
from backend.api.support import router as support_router

__all__ = [
    "websites_router",
    "ingestion_router",
    "widget_router",
    "chat_router",
    "customers_router",
    "support_router",
]
