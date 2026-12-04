#!/usr/bin/env python3
"""Token-authenticated HTTP + WebSocket proxy in front of Chrome DevTools (CDP)
and a noVNC live-view endpoint.

Listens on 0.0.0.0:8080 and forwards:

  - /json/*, /devtools/*   -> Chrome DevTools on 127.0.0.1:9222
  - /vnc/*                 -> websockify + noVNC static files on 127.0.0.1:6080
  - /vnc-url               -> issues a one-time live view URL (JSON)

Authorization:

  1. ?token=... or X-CB-Token matching CB_TOKEN (the run's CI token) or the
     in-memory SESSION_TOKEN issued after a successful proof.
  2. X-CB-Proof naming a git branch in CB_REPO that (a) exists on GitHub,
     (b) was committed within CB_PROOF_MAX_AGE seconds (committer date), and
     (c) has never been used before (single use). Only someone with write
     access to the repo can create such a branch.
  3. VNC paths additionally accept VIEW_TOKEN, a separate view-only token
     handed out through authenticated /vnc-url requests.

CDP webSocketDebuggerUrl values are rewritten so remote agents get a URL that
points back through the public tunnel with the session token already attached.
"""

import asyncio
import json
import os
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

TOKEN = os.environ.get("CB_TOKEN", "")
REPO = os.environ.get("CB_REPO", "")
API_BASE = os.environ.get("CB_API_BASE", "https://api.github.com")
PROOF_MAX_AGE = int(os.environ.get("CB_PROOF_MAX_AGE", "120"))
CDP_UPSTREAM = os.environ.get("CB_UPSTREAM", "http://127.0.0.1:9222")
VNC_UPSTREAM = os.environ.get("CB_VNC_UPSTREAM", "http://127.0.0.1:6080")
PORT = int(os.environ.get("CB_PORT", "8080"))

SESSION_TOKEN = secrets.token_urlsafe(32)
VIEW_TOKEN = secrets.token_urlsafe(24)
USED_PROOFS: set = set()


def _commit_age_seconds(iso_date: str) -> float:
    commit_time = datetime.fromisoformat(iso_date.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - commit_time).total_seconds()


async def proof_authorized(proof: str) -> bool:
    if not proof or not REPO or proof in USED_PROOFS:
        return False
    headers = {"User-Agent": "cloud-browser-proxy"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    try:
        async with ClientSession(timeout=ClientTimeout(total=15)) as session:
            async with session.get(
                f"{API_BASE}/repos/{REPO}/branches/{proof}", headers=headers
            ) as resp:
                if resp.status != 200:
                    return False
                commit_date = (await resp.json())["commit"]["commit"]["committer"]["date"]
    except Exception:
        return False
    try:
        age = _commit_age_seconds(commit_date)
    except Exception:
        return False
    if age < 0 or age > PROOF_MAX_AGE:
        return False
    USED_PROOFS.add(proof)
    return True


async def authorized(request: web.Request) -> bool:
    token = request.query.get("token") or request.headers.get("X-CB-Token", "")
    if (TOKEN and token == TOKEN) or (token == SESSION_TOKEN):
        return True
    proof = request.headers.get("X-CB-Proof", "")
    if proof:
        return await proof_authorized(proof)
    return False


async def vnc_authorized(request: web.Request) -> bool:
    token = request.query.get("token") or request.headers.get("X-CB-Token", "")
    if token == VIEW_TOKEN:
        return True
    return await authorized(request)


def public_base(request: web.Request) -> str:
    host = request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or ""
    proto = request.headers.get("X-Forwarded-Proto", "https")
    return f"{proto}://{host}"


def rewrite_targets(body: bytes, base: str) -> bytes:
    """Point CDP websocket URLs at the public tunnel host with token attached."""
    if base is None:
        return body
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return body
    if "webSocketDebuggerUrl" in data:
        upstream_path = urlsplit(data["webSocketDebuggerUrl"]).path
        data["webSocketDebuggerUrl"] = (
            f"wss://{base.split('://', 1)[-1]}{upstream_path}?token={SESSION_TOKEN}"
        )
        return json.dumps(data).encode()
    return body


async def vnc_url(request: web.Request) -> web.Response:
    if not await authorized(request):
        return web.Response(status=403, text="forbidden")
    url = (
        f"{public_base(request)}/vnc/vnc.html"
        f"?path=/vnc/websockify&token={VIEW_TOKEN}&autoconnect=1&resize=remote"
    )
    return web.json_response({"vnc_url": url})


async def forward_http(request: web.Request) -> web.Response:
    if not await authorized(request):
        return web.Response(status=403, text="forbidden")
    path = request.rel_url.path.rstrip("/") or "/"
    qs = f"?{request.rel_url.query_string}" if request.rel_url.query_string else ""
    url = f"{CDP_UPSTREAM}{path}{qs}"
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        async with session.get(url, headers={"Host": "127.0.0.1:9222"}) as upstream:
            body = await upstream.read()
            if upstream.status == 200 and "json" in upstream.headers.get("Content-Type", ""):
                body = rewrite_targets(body, public_base(request))
            return web.Response(
                body=body,
                status=upstream.status,
                content_type=upstream.headers.get("Content-Type", "application/json").split(";")[0].strip(),
            )


async def pipe(ws_in, ws_out):
    async for msg in ws_in:
        if msg.type == WSMsgType.TEXT:
            await ws_out.send_str(msg.data)
        elif msg.type == WSMsgType.BINARY:
            await ws_out.send_bytes(msg.data)
        elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED):
            break


async def forward_ws(request: web.Request) -> web.WebSocketResponse:
    if not await authorized(request):
        raise web.HTTPForbidden(text="forbidden")
    upstream_url = f"ws://127.0.0.1:9222{request.rel_url.path_qs}"
    client = web.WebSocketResponse(max_msg_size=0)
    await client.prepare(request)
    session = ClientSession(timeout=ClientTimeout(total=None))
    try:
        async with session.ws_connect(
            upstream_url, max_msg_size=0, autoping=True, heartbeat=30
        ) as upstream:
            await asyncio.gather(
                pipe(client, upstream), pipe(upstream, client), return_exceptions=True
            )
    finally:
        await session.close()
    return client


async def forward_vnc_ws(request: web.Request) -> web.WebSocketResponse:
    if not await vnc_authorized(request):
        raise web.HTTPForbidden(text="forbidden")
    sub = request.rel_url.path[len("/vnc/"):]
    qs = f"?{request.rel_url.query_string}" if request.rel_url.query_string else ""
    upstream_url = f"ws://127.0.0.1:6080/{sub}{qs}"
    client = web.WebSocketResponse(max_msg_size=0)
    await client.prepare(request)
    session = ClientSession(timeout=ClientTimeout(total=None))
    try:
        async with session.ws_connect(
            upstream_url, max_msg_size=0, autoping=True, heartbeat=30
        ) as upstream:
            await asyncio.gather(
                pipe(client, upstream), pipe(upstream, client), return_exceptions=True
            )
    finally:
        await session.close()
    return client


async def forward_vnc_http(request: web.Request) -> web.Response:
    if not await vnc_authorized(request):
        return web.Response(status=403, text="forbidden")
    sub = request.rel_url.path[len("/vnc/"):] or ""
    url = f"{VNC_UPSTREAM}/{sub}"
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        async with session.get(url, headers={"Host": "127.0.0.1"}) as upstream:
            body = await upstream.read()
            content_type = upstream.headers.get("Content-Type", "application/octet-stream")
            return web.Response(
                body=body,
                status=upstream.status,
                content_type=content_type.split(";")[0].strip(),
            )


async def screen(request: web.Request) -> web.Response:
    if not await authorized(request):
        return web.Response(status=403, text="forbidden")
    try:
        proc = await asyncio.create_subprocess_exec(
            "import", "-display", ":99", "-window", "root", "png:-",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=30)
        if proc.returncode != 0 or not out:
            return web.Response(status=500, text=err.decode()[:500])
        return web.Response(body=out, content_type="image/png")
    except FileNotFoundError:
        return web.Response(status=500, text="imagemagick not installed")
    except asyncio.TimeoutError:
        return web.Response(status=504, text="screenshot timed out")


async def health(_: web.Request) -> web.Response:
    return web.Response(text="ok")


def main() -> None:
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_get("/health", health)
    app.router.add_get("/vnc-url", vnc_url)
    app.router.add_get("/vnc-url/", vnc_url)
    app.router.add_get("/screen", screen)
    app.router.add_get("/screen/", screen)
    app.router.add_get("/vnc/websockify", forward_vnc_ws)
    app.router.add_get("/vnc/{tail:.*}", forward_vnc_http)
    app.router.add_get("/vnc", forward_vnc_http)
    app.router.add_get("/devtools/browser/{tail:.*}", forward_ws)
    app.router.add_get("/devtools/page/{tail:.*}", forward_ws)
    app.router.add_get("/devtools/{tail:.*}", forward_http)
    app.router.add_get("/json/version{slash:/?}", forward_http)
    app.router.add_get("/json/list{slash:/?}", forward_http)
    app.router.add_get("/json/new{slash:/?}", forward_http)
    app.router.add_get("/json/close/{tail:.*}", forward_http)
    app.router.add_get("/json{slash:/?}", forward_http)
    print("cdp-proxy: listening on 0.0.0.0:%d" % PORT, flush=True)
    web.run_app(app, host="0.0.0.0", port=PORT, print=None)


if __name__ == "__main__":
    main()
