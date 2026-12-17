"""One adapter per app. See base.App for what an adapter must do."""

from .base import DONE, GONE, OPEN, App, Link

__all__ = ["App", "DONE", "GONE", "Link", "OPEN"]
