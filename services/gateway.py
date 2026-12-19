import asyncio
import os

import httpx
from fastapi import HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

from .common import check, service

app = service("gateway")
targets = {
    name: os.getenv(name.upper(), f"http://127.0.0.1:{9211 + i}")
    for i, name in enumerate(["iam", "cloud", "cluster", "operations"])
}


@app.middleware("http")
async def secure(req, call_next):
    host = os.getenv("ATLAS_HOST")
    if host and req.url.hostname != host and req.url.path not in ("/ready", "/health"):
        return Response("租户域名不匹配", status_code=421)
    resp = await call_next(req)
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/ready")
async def readiness():
    async with httpx.AsyncClient(trust_env=False, timeout=1.5) as client:

        async def check_service(name, url):
            try:
                r = await asyncio.wait_for(
                    client.get(url + "/ready" + ("?worker=true" if name == "cloud" else "")), timeout=2
                )
                return r.status_code == 200 and r.json() == {"service": name, "ready": True}
            except (TimeoutError, httpx.HTTPError, ValueError):
                return False

        results = await asyncio.gather(*(check_service(k, v) for k, v in targets.items()))
    check(all(results), "依赖服务未就绪", 503)
    return {"service": "gateway", "ready": True}


@app.api_route("/api/{name}/{path:path}", methods=["GET", "POST", "DELETE", "PUT"])
async def forward(name: str, path: str, request: Request):
    check(name in targets and ".." not in path, "服务不存在", 404)
    if request.method != "GET":
        check(request.headers.get("x-atlas") == "1", "缺少请求头", 403)
    limit = 12_000_000 if name == "cloud" and path == "billing" and request.method == "POST" else 512000
    payload = bytearray()
    async for part in request.stream():
        check(len(payload) + len(part) < limit, "请求过大", 413)
        payload.extend(part)
    body = bytes(payload)
    headers = {k: v for k, v in request.headers.items() if k in ("cookie", "content-type")}
    if name == "operations" and path == "report":
        headers["x-machine-token"] = request.headers.get("x-machine-token", "")
    if name == "cloud" and path in ("agent/claim", "agent/report", "agent/start", "agent/health"):
        headers["x-worker-token"] = request.headers.get("x-worker-token", "")
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=65) as client:
            res = await client.request(
                request.method,
                targets[name] + "/" + path,
                params=request.query_params,
                headers=headers,
                content=body,
            )
    except httpx.HTTPError:
        raise HTTPException(503, "服务暂不可用")
    response = Response(res.content, status_code=res.status_code)
    for k, v in res.headers.multi_items():
        if k in ("set-cookie", "location", "content-type"):
            response.headers.append(k, v)
    return response


app.mount("/", StaticFiles(directory="web", html=True), name="web")
