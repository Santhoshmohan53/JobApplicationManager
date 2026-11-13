"""
FastAPI application entry point for JobApplicationManager.
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pathlib import Path
from sqlalchemy.orm import Session

from app.config import settings
from app.core.logging_config import logger
from app.database.database import get_db, check_database_integrity
from app.database.migrations import run_migrations
from app.core.recovery import reconcile_application_states

# Import route modules
from app.api.routes_jobs import router as jobs_router
from app.api.routes_applications import router as applications_router
from app.api.routes_candidates import router as candidates_router
from app.api.routes_settings import router as settings_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown lifecycle management."""
    logger.info("Starting %s v1.0.0...", settings.APP_NAME)
    settings.ensure_directories()
    
    # Run DB migrations and integrity checks
    try:
        run_migrations()
    except Exception as e:
        logger.error("Failed to run migrations / integrity checks on startup: %s", e)
        raise

    # Reconcile uncommitted or interrupted states from previous run
    try:
        reconcile_application_states()
    except Exception as e:
        logger.warning("Application state reconciliation warning: %s", e)

    logger.info("%s ready and listening on http://%s:%d", settings.APP_NAME, settings.APP_HOST, settings.APP_PORT)
    yield
    logger.info("Shutting down %s...", settings.APP_NAME)

app = FastAPI(
    title="Job Application Manager",
    description="Local-first Job Discovery, Evaluation, Application Preparation and Tracking",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register API Routers
app.include_router(jobs_router, prefix="/api/jobs", tags=["Jobs"])
app.include_router(applications_router, prefix="/api/applications", tags=["Applications"])
app.include_router(candidates_router, prefix="/api/candidates", tags=["Candidates"])
app.include_router(settings_router, prefix="/api/settings", tags=["Settings & System"])

# Mount static frontend files
frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

@app.get("/")
def read_root():
    """Serve the single-page application dashboard."""
    index_file = frontend_dir / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"message": "Job Application Manager API is running", "dashboard": "frontend/index.html not found"}

@app.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    """Health check endpoint verifying database connectivity and system status."""
    integrity = check_database_integrity()
    return {
        "status": "healthy" if integrity["integrity_check"] == "OK" else "degraded",
        "app_name": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "database": integrity,
    }
