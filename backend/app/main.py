from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import analyses, datasets, definitions
from app.config import get_settings
from app.db.mongo import connect, disconnect
from app.sql.executor import connection


@asynccontextmanager
async def lifespan(_: FastAPI):
    connection()
    await connect()
    yield
    await disconnect()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="AI Data Analyst", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(datasets.router)
    app.include_router(analyses.router)
    app.include_router(definitions.router)

    @app.get("/api/health")
    async def health():
        return {
            "status": "ok",
            "gemini_configured": bool(settings.gemini_api_key),
            "mongodb_configured": bool(settings.mongodb_uri),
        }

    return app


app = create_app()
