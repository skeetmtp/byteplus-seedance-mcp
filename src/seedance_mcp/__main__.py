"""Entry point: run the server over MCP stdio.

uv run python -m seedance_mcp
"""

from __future__ import annotations

import asyncio
import sys


def main() -> None:
    from .server import mcp, shutdown

    try:
        mcp.run(transport="stdio")
    except KeyboardInterrupt:  # pragma: no cover - interactive
        pass
    finally:
        try:
            asyncio.run(shutdown())
        except RuntimeError:  # pragma: no cover - loop already gone
            pass


if __name__ == "__main__":
    # stdout is the MCP transport; anything printed there corrupts the protocol.
    sys.stdout.reconfigure(line_buffering=True)
    main()
