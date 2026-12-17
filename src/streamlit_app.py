"""Warm Portal search storage and own its Dictionary transport during Streamlit startup."""
from __future__ import annotations

import logging
import sys

from streamlit.web.cli import main as streamlit_main

from src.config import get_environment, get_redis_url
from src.db import read_search_catalog
from src.services.dd_client import streamlit_dictionary_pool

logger = logging.getLogger(__name__)


def main() -> None:
    try:
        read_search_catalog()
    except Exception as exc:
        if get_environment() != "development" or get_redis_url():
            raise RuntimeError("The Portal search catalog is not ready.") from exc
        logger.warning("Could not warm the Portal catalog (%s).", type(exc).__name__)
    with streamlit_dictionary_pool():
        streamlit_main(["run", "app.py", *sys.argv[1:]], prog_name="streamlit")


if __name__ == "__main__":
    main()
