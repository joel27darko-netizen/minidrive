import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.database import Base, engine, SessionLocal
from app.core.config import settings, BASE_DIR, DEFAULT_DEV_SECRET_KEY
from app.routers import (
    auth_router, files_router, share_router, misc_router, tags_router,
    presence_router, chunked_upload_router,
)
from app.services.chunked_upload_service import cleanup_stale_sessions

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("minidrive")

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.SECRET_KEY == DEFAULT_DEV_SECRET_KEY:
        logger.warning(
            "=" * 70 + "\n"
            "SECURITY WARNING: MINIDRIVE_SECRET_KEY is not set, so the app is\n"
            "using the default development key committed in this repo's source.\n"
            "Anyone who has read this codebase can forge valid login tokens for\n"
            "ANY account. Set a random MINIDRIVE_SECRET_KEY environment variable\n"
            "before deploying this anywhere reachable by other people.\n"
            "  e.g. export MINIDRIVE_SECRET_KEY=$(python3 -c \"import secrets; print(secrets.token_hex(32))\")\n"
            + "=" * 70
        )
    db = SessionLocal()
    try:
        cleanup_stale_sessions(db)
    finally:
        db.close()
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

app.include_router(auth_router.router)
app.include_router(files_router.router)
app.include_router(share_router.router)
app.include_router(share_router.public_router)
app.include_router(misc_router.router)
app.include_router(tags_router.router)
app.include_router(presence_router.router)
app.include_router(chunked_upload_router.router)
app.include_router(chunked_upload_router.thumb_router)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """
    Baseline security headers on every response. A few notes on the choices here:
    - CSP allows 'unsafe-inline' for style-src only (the frontend sets inline
      style="" attributes for things like tag colors) but keeps script-src locked
      to 'self' -- no inline scripts, no third-party script origins.
    - img-src includes blob: because thumbnails/downloads are fetched via
      authenticated JS and rendered from blob URLs (an <img src="..."> can't
      carry an Authorization header, so this is the standard workaround).
    - connect-src includes ws:/wss: for the presence websocket.
    - HSTS is intentionally omitted here since this serves plain HTTP in local/dev
      use; put a reverse proxy (or Strict-Transport-Security at that layer) in
      front of this for any real HTTPS deployment.
    """
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' blob: data:; "
        "font-src 'self'; "
        "connect-src 'self' ws: wss:; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'"
    )
    return response


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    logger.warning(f"HTTP {exc.status_code} on {request.url.path}: {exc.detail}")
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    logger.warning(f"Validation error on {request.url.path}: {exc.errors()}")
    return JSONResponse(status_code=422, content={"detail": exc.errors()})


@app.get("/")
def index():
    return FileResponse(str(BASE_DIR / "templates" / "index.html"))


@app.get("/share/{token}")
def share_page(token: str):
    return FileResponse(str(BASE_DIR / "templates" / "share.html"))


@app.get("/health")
def health():
    return {"status": "ok"}
