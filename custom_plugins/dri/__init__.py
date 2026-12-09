"""RotorHazard plugin that publishes race results to the DRI rating platform."""

from __future__ import annotations

from typing import Any

__all__ = ["initialize"]


def initialize(rhapi: Any) -> None:
    """Initialize the plugin (called by RotorHazard at startup)."""
    from .plugin import DriPlugin

    DriPlugin(rhapi).initialize()
