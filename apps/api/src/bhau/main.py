"""Entry point.

``uvicorn bhau.main:app`` -- the path the root package.json already expects.
"""

from bhau.api.app import app

__all__ = ["app"]
