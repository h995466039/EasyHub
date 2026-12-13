"""Playwright-driven E2E acceptance run for the Easy Hub backend.

The Vue demo is not wired to HTTP yet, so the browser surface for this backend
is its Swagger UI. Every test below expands an operation, clicks "Try it out",
fills the real form, clicks "Execute" and asserts the live HTTP response.
"""

from __future__ import annotations

__version__ = "1.0.0"
