"""FastAPI surface (Phase 1: health only; routes land in Phase 5)."""

from .main import app, create_app

__all__ = ["app", "create_app"]
