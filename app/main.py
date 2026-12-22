from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from app.core.config import settings
from app.core.database import engine
from app.api.routes import router

app=FastAPI(title=settings.app_name,version="1.0.0")
app.add_middleware(CORSMiddleware,allow_origins=settings.allowed_origins,allow_credentials=True,
                   allow_methods=["*"],allow_headers=["*"])
app.include_router(router,prefix="/api/v1")

@app.get("/health")
def health():
    try:
        with engine.connect() as c: c.execute(text("SELECT 1"))
        return {"status":"ok","database":"connected"}
    except Exception:
        return {"status":"error","database":"unavailable"}

@app.get("/")
def root():
    return {"service":settings.app_name,"docs":"/docs"}
