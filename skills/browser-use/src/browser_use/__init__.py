"""Public Python API for Cra browser control."""
from .browser import Browser
from .protocol import BrowserError

__all__ = ["Browser", "BrowserError", "cra"]


def __getattr__(name: str) -> Browser:
    if name == "cra":
        return Browser()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))
