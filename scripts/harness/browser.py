"""Start the pinned browser before opening a page or performing any UI actions."""
import logging
import os

from playwright.sync_api import Error


def launch_chromium(browser_type, **options):
    mode = os.environ.get("ROUTER_BROWSER", "headless")
    if mode not in {"live", "headless"}:
        raise ValueError("ROUTER_BROWSER must be live or headless")
    options.setdefault("headless", mode == "headless")
    try:
        return browser_type.launch(**options)
    except Error as crash:
        if "SIGSEGV" not in str(crash) and "Received signal 11" not in str(crash):
            raise
        logging.getLogger(__name__).warning("Chromium crashed during launch. Starting a fresh process once.")
        return browser_type.launch(**options)
