from fastapi import FastAPI

from app.api.routes.chat import router as chat_router
from app.api.routes.agent_actions import router as agent_actions_router
from app.api.routes.approvals import router as approvals_router
from app.api.routes.conversations import router as conversations_router
from app.api.routes.customers import router as customers_router
from app.api.routes.health import router as health_router
from app.api.routes.orders import router as orders_router
from app.api.routes.safety import router as safety_router
from app.api.routes.tickets import router as tickets_router
from app.api.routes.auth import router as auth_router

from app.core.config import settings

import app.database.models


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
)


app.include_router(health_router)
app.include_router(customers_router)
app.include_router(orders_router)
app.include_router(conversations_router)
app.include_router(tickets_router)
app.include_router(agent_actions_router)
app.include_router(approvals_router)
app.include_router(safety_router)
app.include_router(chat_router)
app.include_router(auth_router)