from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.api.routes import analytics, auth, campaigns, dashboard, datasets, documents, ethics, excerpts, features, jobs, repositories, settings as settings_routes
from backend.app.services.corpus_pipeline import cleanup_abandoned_temp_files
from backend.app.core.config import get_settings
from backend.app.core.logging_config import configure_logging
from backend.app.db.base import Base
from backend.app.db.session import engine
import backend.app.models  # noqa: F401

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    app_settings = get_settings()
    app_settings.ensure_directories()
    # Ensure schema exists for local non-alembic development runs (Docker runs alembic upgrade head)
    Base.metadata.create_all(bind=engine)
    # Clean up any abandoned temporary files from crashed/interrupted previous runs
    cleanup_abandoned_temp_files(max_age_seconds=3600)
    logger.info("Academic Corpus Harvester v%s started (%s)", app_settings.app_version, app_settings.arh_env)
    yield
    logger.info("Academic Repository Harvester shutting down.")


def create_app() -> FastAPI:
    app_settings = get_settings()
    app = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description="Production application for ethically harvesting publicly accessible university digital repositories and preparing reproducible ML research datasets.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    app.include_router(auth.router)
    app.include_router(dashboard.router)
    app.include_router(repositories.router)
    app.include_router(jobs.router)
    app.include_router(documents.router)
    app.include_router(excerpts.router)
    app.include_router(datasets.router)
    app.include_router(campaigns.router)
    app.include_router(features.router)
    app.include_router(analytics.router)
    app.include_router(ethics.router)
    app.include_router(settings_routes.router)

    # Optionally serve compiled React frontend when running unified container
    dist_dir = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                return {"detail": "Not found"}
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(dist_dir.resolve())):
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
