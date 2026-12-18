import asyncio
import logging
import os
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.core.config import BASE_DIR, settings
from app.core.database import init_db
from app.core.seed_demo import seed_demo_account
from app.routers import auth

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown hooks."""
    # Ensure upload directory exists
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    # Initialize database tables
    await init_db()
    # Idempotently provision the reviewer/demo account (admin@krishikhata.com).
    # No-ops instantly if it already exists; never touches real accounts.
    try:
        await seed_demo_account()
    except Exception:
        logging.getLogger("seed_demo").exception("Demo account seeding failed; continuing startup.")
    # Load the soybean model in the background so the first diagnosis after a
    # (cold) start does not wait for TensorFlow to load the network.
    # Disabled on small hosts (PRELOAD_MODEL=0), where loading TensorFlow at
    # startup starves the health check; the model then loads on first use.
    if os.environ.get("PRELOAD_MODEL", "1") != "0":
        asyncio.get_running_loop().run_in_executor(None, _warm_up_model)
    yield


def _warm_up_model() -> None:
    try:
        from app.services.vision_ai import _get_soybean_model
        _get_soybean_model()
        logging.getLogger("vision_ai").info("Soybean model loaded.")
    except Exception:
        logging.getLogger("vision_ai").exception("Soybean model warm-up failed; it will load on first use.")

app = FastAPI(
    title=settings.PROJECT_NAME,
    version="2.0.0",
    description="Next-Gen Agricultural Operating System & Smart Khata Ledger API",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from app.routers import auth, crops, drone, khata, market_weather

# Static file serving for drone captures
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
app.mount(
    "/uploads",
    StaticFiles(directory=os.path.dirname(settings.UPLOAD_DIR)),
    name="uploads"
)

# Mount Routers
app.include_router(auth.router, prefix=settings.API_V1_STR)
app.include_router(crops.router, prefix=settings.API_V1_STR)
app.include_router(khata.router, prefix=settings.API_V1_STR)
app.include_router(drone.router, prefix=settings.API_V1_STR)
app.include_router(market_weather.router, prefix=settings.API_V1_STR)

@app.get(f"{settings.API_V1_STR}/health", tags=["Health"])
async def health_check():
    """System health check endpoint."""
    return {
        "status": "healthy",
        "service": settings.PROJECT_NAME,
        "version": "2.0.0",
        "environment": settings.ENVIRONMENT
    }


# Serve the built React app from the same service in production, so the whole
# system is reachable from one URL. In development Vite serves the frontend.
FRONTEND_DIST = Path(os.environ.get("FRONTEND_DIST", BASE_DIR.parent / "frontend" / "dist"))

if (FRONTEND_DIST / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_frontend(full_path: str):
        if full_path.startswith(("api/", "uploads/")):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
