"""WSGI entry point for providers without native ASGI support."""
from a2wsgi import ASGIMiddleware

from .api import app

application = ASGIMiddleware(app)
