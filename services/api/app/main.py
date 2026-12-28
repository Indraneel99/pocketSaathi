import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.agent.routes import router as approvals_router
from app.auth.routes import router as auth_router
from app.chat.routes import router as chat_router
from app.computer.provisioner import idle_reaper_loop
from app.computer.routes import router as computer_router
from app.config import get_settings
from app.db import engine
from app.demo.routes import router as demo_router
from app.memory.memory_routes import router as memories_router
from app.memory.routes import router as onboarding_router
from app.proactive.briefing_routes import router as briefings_router
from app.proactive.routes import router as suggestions_router
from app.proactive.scheduler import start_scheduler, stop_scheduler
from app.realtime import router as realtime_router
from app.worker.routes import router as tasks_router
from app.worker.runner import worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    reaper = asyncio.create_task(idle_reaper_loop())
    await worker.start()
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()
        reaper.cancel()
        await worker.stop()
        await engine.dispose()


app = FastAPI(title="pocketSaathi API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(computer_router)
app.include_router(demo_router)
app.include_router(onboarding_router)
app.include_router(memories_router)
app.include_router(chat_router)
app.include_router(approvals_router)
app.include_router(realtime_router)
app.include_router(tasks_router)
app.include_router(suggestions_router)
app.include_router(briefings_router)


@app.get("/api/health")
async def health() -> dict[str, str]:
    db = "ok"
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except (OSError, SQLAlchemyError):
        db = "unavailable"
    return {"status": "ok", "db": db}
