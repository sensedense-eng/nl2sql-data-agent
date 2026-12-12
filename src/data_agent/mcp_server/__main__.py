"""python -m data_agent.mcp_server --role sp [--no-ask]   (stdio transport; see docs/mcp_setup.md)"""
from __future__ import annotations

import argparse
import sys

from data_agent.config import APP_ROLES, load_settings
from data_agent.service.core import Service, service_llm


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="data_agent.mcp_server")
    ap.add_argument("--role", required=True, choices=list(APP_ROLES),
                    help="fixed for the life of the process; tools cannot change it")
    ap.add_argument("--no-ask", action="store_true", help="do not offer the ask tool (no model calls)")
    args = ap.parse_args(argv)
    settings = load_settings()
    llm = None if args.no_ask else service_llm(settings, "mcp")
    service = Service(settings, source="mcp", llm=llm, roles=(args.role,), cache=True)
    from data_agent.mcp_server.server import build_server
    try:
        build_server(service, args.role, allow_ask=not args.no_ask).run("stdio")
    finally:
        service.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
