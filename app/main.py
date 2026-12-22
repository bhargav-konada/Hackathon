from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import text
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.seed import seed_database
from app.api.routes import router
import app.models.entities  # noqa: F401 — ensure models are registered on Base.metadata

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_FILE = BASE_DIR / "smartbus.html"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_init_db:
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
    yield


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api/v1")


@app.get("/health")
def health():
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected", "dialect": engine.dialect.name}
    except Exception:
        return {"status": "error", "database": "unavailable"}


@app.get("/api/info")
def api_info():
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "health": "/health",
        "ui": "/",
    }


@app.get("/", include_in_schema=False)
def frontend():
    if FRONTEND_FILE.exists():
        return FileResponse(FRONTEND_FILE)
    return {"service": settings.app_name, "docs": "/docs"}
