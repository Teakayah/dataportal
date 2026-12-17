"""Warm Portal search storage and own its Dictionary transport during Streamlit startup."""
from __future__ import annotations

import logging
import sys
from importlib import import_module

from streamlit.web.cli import main as streamlit_main

from src.config import get_environment, get_redis_url
from src.db import check_readiness
from src.platform_auth import browser_auth
from src.services.dd_client import streamlit_dictionary_pool

logger = logging.getLogger(__name__)


def main() -> None:
    try:
        check_readiness()
    except Exception as exc:
        if get_environment() != "development" or get_redis_url():
            raise RuntimeError("The Portal search catalog is not ready.") from exc
        logger.warning("Could not warm the Portal catalog (%s).", type(exc).__name__)
    # The entry point has no session side effects when imported as a module.
    browser_auth()
    import_module("app").prepare_ui()
    with streamlit_dictionary_pool():
        streamlit_main(["run", "app.py", *sys.argv[1:]], prog_name="streamlit")


if __name__ == "__main__":
    main()
