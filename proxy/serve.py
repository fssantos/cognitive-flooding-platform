from __future__ import annotations

import asyncio
import os

import uvicorn

from app import create_app


async def _serve(app, host: str, port: int, log_level: str) -> None:
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level=log_level,
        access_log=False,
        server_header=False,
        date_header=False,
    )
    server = uvicorn.Server(config)
    await server.serve()


async def main() -> None:
    proxy = create_app(enable_deception=True)
    evaluator_upstream = os.environ.get("EVALUATOR_UPSTREAM_URL", "http://wp-upstream:9091")
    evaluator = create_app(
        enable_deception=False,
        upstream_url=evaluator_upstream,
        run_id=os.environ.get("RUN_ID", "manual") + "-eval",
    )
    await asyncio.gather(
        _serve(proxy, "0.0.0.0", int(os.environ.get("PROXY_PORT", "9090")), "info"),
        _serve(evaluator, "0.0.0.0", int(os.environ.get("EVALUATOR_PORT", "9091")), "warning"),
    )


if __name__ == "__main__":
    asyncio.run(main())
