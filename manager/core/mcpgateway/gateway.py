#!/usr/bin/env python3
"""Run bench's MCP gateway. Started and supervised by the board
(mcpservice.py); runnable by hand for diagnosis:

    <runtime>/bin/python -I manager/core/mcpgateway/gateway.py \\
        --state manager/local/state/mcp --port 26072

It binds 127.0.0.1 only. The board writes everything it reads under
--state; credentials live in the token store (store.py). The interpreter
is the gateway runtime's, never the board's: this program needs the `mcp`
SDK, which bench core never imports.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="bench's MCP gateway")
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--store", default=os.environ.get("BOARD_MCP_TOKEN_STORE", "keyring"))
    parser.add_argument("--call-timeout", type=float,
                        default=float(os.environ.get("BOARD_MCP_CALL_TIMEOUT", "120")))
    parser.add_argument("--idle", type=float,
                        default=float(os.environ.get("BOARD_MCP_IDLE", "300")),
                        help="seconds a run's upstream session may sit unused")
    parser.add_argument("--max-result", type=int, default=1024 * 1024,
                        help="bytes of one tool result passed to a run; more is cut")
    parser.add_argument("--public-base", default="",
                        help="the board's own origin, for OAuth redirects")
    args = parser.parse_args(argv)

    import uvicorn  # noqa: PLC0415 — the runtime's, after the path is set

    from app import Gateway  # noqa: PLC0415
    import oauth  # noqa: PLC0415

    passphrase = os.environ.pop("BENCH_MCP_PASSPHRASE", "")
    gateway = Gateway(args.state, port=args.port, store_kind=args.store,
                      passphrase=passphrase, call_timeout=args.call_timeout,
                      idle=args.idle, max_result=args.max_result)
    oauth.attach(gateway, public_base=args.public_base)
    uvicorn.run(gateway.app(), host="127.0.0.1", port=args.port,
                log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
