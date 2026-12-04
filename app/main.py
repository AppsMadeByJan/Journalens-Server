"""Journalens server: the optional self-hosted storage for the Journalens app."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.db import SessionLocal, init_db
from app.rate_limit import limiter
from app.routers import auth as auth_router
from app.routers import entries as entries_router
from app.routers import exporter as exporter_router
from app.routers import journals as journals_router
from app.routers import importer as importer_router
from app.routers import locations as locations_router
from app.routers import media as media_router
from app.routers import photos as photos_router
from app.routers import settings_admin as settings_admin_router
from app.routers import stats as stats_router
from app.routers import tags as tags_router
from app.routers.auth import ensure_bootstrap_user

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # The container runs `alembic upgrade head` first (docker-entrypoint.sh);
    # this only covers running uvicorn by hand.
    init_db()
    db = SessionLocal()
    try:
        ensure_bootstrap_user(db)
    finally:
        db.close()
    yield


app = FastAPI(title="Journalens Server", version="1.0.0", lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

app.include_router(auth_router.router)
app.include_router(journals_router.router)
app.include_router(locations_router.router)
app.include_router(entries_router.router)
app.include_router(stats_router.router)
app.include_router(tags_router.router)
app.include_router(importer_router.router)
app.include_router(exporter_router.router)
app.include_router(settings_admin_router.router)
app.include_router(media_router.router)
app.include_router(photos_router.router)


@app.get("/", response_class=PlainTextResponse, include_in_schema=False)
def root() -> str:
    return "Journalens Server is running. There is no web interface: connect with the Journalens app.\n"


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
