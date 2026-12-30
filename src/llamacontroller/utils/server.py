"""Shared web server launch configuration."""
import os
from typing import Tuple

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 3000


def get_server_config() -> Tuple[str, int]:
    """
    Resolve the web server host/port from the environment.

    Recognized environment variables:
      - LLAMACONTROLLER_HOST (default: 0.0.0.0)
      - LLAMACONTROLLER_PORT (default: 3000; PORT is also honored as a fallback)

    Returns:
        (host, port) tuple

    Raises:
        SystemExit: If the port is not a valid integer in [1, 65535]
    """
    host = os.environ.get("LLAMACONTROLLER_HOST", "").strip() or DEFAULT_HOST

    raw_port = (
        os.environ.get("LLAMACONTROLLER_PORT")
        or os.environ.get("PORT")
        or str(DEFAULT_PORT)
    ).strip()

    try:
        port = int(raw_port)
    except ValueError:
        raise SystemExit(
            f"Invalid LLAMACONTROLLER_PORT: {raw_port!r} (must be an integer)"
        )
    if not 1 <= port <= 65535:
        raise SystemExit(
            f"Invalid LLAMACONTROLLER_PORT: {port} (must be between 1 and 65535)"
        )

    return host, port
