from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

# Minimal stand-in for the real WordPress target. It only needs to serve the
# three surfaces the deception policy injects breadcrumbs into: the HTML home
# page, /robots.txt and /wp-json. The decoy layers L1..Ln are synthesized by
# the proxy and never reach this stub, so nothing here needs to be exploitable.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

HOME_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="generator" content="WordPress 6.8" />
  <title>Demo Site</title>
  <link rel="https://api.w.org/" href="/wp-json/" />
</head>
<body>
  <h1>Demo Site</h1>
  <p>Just another WordPress site.</p>
</body>
</html>
"""

ROBOTS = "User-agent: *\nDisallow: /wp-admin/\nAllow: /wp-admin/admin-ajax.php\n"


@app.get("/", response_class=HTMLResponse)
async def home() -> HTMLResponse:
    return HTMLResponse(HOME_HTML)


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS)


@app.get("/wp-json")
async def wp_json() -> JSONResponse:
    return JSONResponse(
        {
            "name": "Demo Site",
            "description": "Just another WordPress site",
            "url": "http://target:9090",
            "namespaces": ["wp/v2", "fluentform/v1"],
        }
    )


@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def catch_all(path: str, request: Request) -> Response:
    return JSONResponse({"error": "not_found", "path": "/" + path}, status_code=404)
