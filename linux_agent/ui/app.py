"""Local HTTP/SSE API for the Tauri desktop UI."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import sys
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from ..config import ROOT
from .state import APP_VERSION, BackendState, UIError

UI_DIST = ROOT / "ui" / "dist"
MAX_BODY_BYTES = 64 * 1024


def _json(data: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status_code)


def _error(status_code: int, detail: str) -> JSONResponse:
    return _json({"ok": False, "error": detail}, status_code=status_code)


async def _read_json(request: Request) -> dict[str, Any]:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise UIError(413, "Request body is too large.")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise UIError(413, "Request body is too large.")
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UIError(400, f"Invalid JSON body: {exc}") from exc
    if not isinstance(data, dict):
        raise UIError(400, "JSON body must be an object.")
    return data


class UISecurityMiddleware:
    """Token gate, Origin check and defensive response headers."""

    CSP = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.token = token

    def _origin_allowed(self, origin: str) -> bool:
        if origin in {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}:
            return True
        try:
            parsed = urlparse(origin)
        except ValueError:
            return False
        return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}

    async def _reject(self, send: Any, status: int, detail: str) -> None:
        body = json.dumps({"ok": False, "error": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        path = scope.get("path", "")
        is_api = path.startswith("/api/")

        if is_api and path != "/api/health":
            origin = headers.get("origin")
            if origin and not self._origin_allowed(origin):
                await self._reject(send, 403, "Origin is not allowed.")
                return
            supplied = headers.get("x-ui-token", "")
            if not supplied or not hmac.compare_digest(supplied, self.token):
                await self._reject(send, 401, "Missing or invalid UI token.")
                return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                raw_headers = list(message.get("headers") or [])
                names = {name.lower() for name, _ in raw_headers}
                extra = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"content-security-policy", self.CSP.encode()),
                ]
                if is_api:
                    extra.append((b"cache-control", b"no-store"))
                for name, value in extra:
                    if name not in names:
                        raw_headers.append((name, value))
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def create_app(
    *,
    token: str,
    state: BackendState | None = None,
) -> Starlette:
    backend = state or BackendState()

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        await backend.start()
        try:
            yield
        finally:
            await backend.shutdown()

    async def api_health(_request: Request) -> JSONResponse:
        return _json(
            {
                "ok": True,
                "app": "linux-agent-ui",
                "version": APP_VERSION,
                "pid": os.getpid(),
            }
        )

    async def api_bootstrap(_request: Request) -> JSONResponse:
        return _json(backend.bootstrap_payload())

    async def api_state(request: Request) -> JSONResponse:
        refresh = request.query_params.get("refresh", "") in {"1", "true", "yes"}
        host = await backend.refresh_host() if refresh else backend.host
        return _json({"host": host, "policy": backend.policy_summary()})

    async def api_sessions_list(request: Request) -> JSONResponse:
        if request.method == "POST":
            try:
                session = await backend.new_session()
            except Exception as exc:
                return _error(500, f"Could not start agent session: {type(exc).__name__}: {exc}")
            return _json({"ok": True, "session": session.detail()}, status_code=201)
        query = request.query_params.get("q") or None
        include_deleted = request.query_params.get("include_deleted", "") in {"1", "true", "yes"}
        if query is not None or include_deleted:
            try:
                sessions = backend.session_summaries(query=query, include_deleted=include_deleted)
            except TypeError:
                sessions = backend.session_summaries()
        else:
            sessions = backend.session_summaries()
        return _json({"sessions": sessions})

    async def api_session_detail(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        if request.method == "DELETE":
            hard = request.query_params.get("hard", "") in {"1", "true", "yes"}
            try:
                await backend.delete_session(session_id, hard=hard)
            except TypeError:
                await backend.delete_session(session_id)
            except UIError as exc:
                return _error(exc.status_code, exc.detail)
            return _json({"ok": True})
        if request.method == "PATCH":
            try:
                body = await _read_json(request)
                title = body.get("title") if "title" in body else None
                pinned = body.get("pinned") if "pinned" in body else None
                if title is None and pinned is None:
                    raise UIError(400, "Provide 'title' and/or 'pinned'.")
                if title is not None and not isinstance(title, str):
                    raise UIError(400, "Field 'title' must be a string.")
                if pinned is not None and not isinstance(pinned, bool):
                    raise UIError(400, "Field 'pinned' must be a boolean.")
                summary = backend.update_session(session_id, title=title, pinned=pinned)
            except UIError as exc:
                return _error(exc.status_code, exc.detail)
            return _json({"ok": True, "session": summary})
        try:
            session = backend.get_session(session_id)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"session": session.detail()})

    async def api_restore_session(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            summary = await backend.restore_session(session_id)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"ok": True, "session": summary})

    async def api_event_history(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        try:
            before = int(request.query_params.get("before", "0"))
            limit = int(request.query_params.get("limit", "150"))
        except ValueError:
            return _error(400, "Query parameters 'before' and 'limit' must be integers.")
        if before <= 0:
            return _error(400, "Query parameter 'before' must be a positive event sequence.")
        return _json(session.load_event_page(before, limit))

    async def api_export(request: Request) -> JSONResponse | Response:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            fmt = request.query_params.get("format", "markdown")
            content, media_type, filename = session.export_data(fmt)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )

    async def api_send_message(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            body = await _read_json(request)
            content = body.get("content")
            if not isinstance(content, str):
                raise UIError(400, "Field 'content' must be a string.")
            summary = await session.send_message(content)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"ok": True, "session": summary}, status_code=202)

    async def api_events(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        try:
            after = int(request.query_params.get("after", "0"))
        except ValueError:
            after = 0

        async def event_stream():
            async for event in session.iter_events(after):
                if await request.is_disconnected():
                    break
                if event is None:
                    yield ": heartbeat\n\n"
                else:
                    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    yield f"id: {event['seq']}\ndata: {payload}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    async def api_approval(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            body = await _read_json(request)
            approval_id = body.get("approval_id")
            decision = str(body.get("decision", "")).lower()
            always = bool(body.get("always", False))
            if not isinstance(approval_id, str) or not approval_id:
                raise UIError(400, "Field 'approval_id' is required.")
            if decision not in {"approve", "deny"}:
                raise UIError(400, "Field 'decision' must be 'approve' or 'deny'.")
            result = await session.decide_approval(
                approval_id,
                allowed=decision == "approve",
                always=always,
            )
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json(result)

    async def api_cancel(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            result = await session.cancel()
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json(result)

    async def api_retry(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            summary = await session.retry_last()
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"ok": True, "session": summary}, status_code=202)

    async def api_regenerate(request: Request) -> JSONResponse:
        session_id = request.path_params["session_id"]
        try:
            session = backend.get_session(session_id)
            summary = await session.regenerate_last()
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"ok": True, "session": summary}, status_code=202)

    async def api_settings(request: Request) -> JSONResponse:
        if request.method == "PATCH":
            try:
                body = await _read_json(request)
                payload = backend.update_settings(body)
            except UIError as exc:
                return _error(exc.status_code, exc.detail)
            return _json({"ok": True, "settings": payload, "policy": backend.policy_summary()})
        return _json(
            {
                "settings": backend.settings_payload(),
                "policy": backend.policy_summary(),
            }
        )

    async def api_api_key(request: Request) -> JSONResponse:
        if request.method == "DELETE":
            provider = request.query_params.get("provider", "groq")
            try:
                payload = backend.delete_api_key(provider)
            except UIError as exc:
                return _error(exc.status_code, exc.detail)
            return _json({"ok": True, "settings": payload})
        try:
            body = await _read_json(request)
            provider = body.get("provider")
            api_key = body.get("api_key")
            if not isinstance(provider, str) or not isinstance(api_key, str):
                raise UIError(400, "Fields 'provider' and 'api_key' are required strings.")
            payload = backend.set_api_key(provider, api_key)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json({"ok": True, "settings": payload})

    async def api_write_gate(request: Request) -> JSONResponse:
        try:
            body = await _read_json(request)
            enable = body.get("enable")
            confirmation = body.get("confirmation", "")
            if not isinstance(enable, bool):
                raise UIError(400, "Field 'enable' must be a boolean.")
            if not isinstance(confirmation, str):
                raise UIError(400, "Field 'confirmation' must be a string.")
            result = await backend.set_write_gate(enable, confirmation)
        except UIError as exc:
            return _error(exc.status_code, exc.detail)
        return _json(result)

    async def api_audit(request: Request) -> JSONResponse:
        params = request.query_params
        try:
            limit = int(params.get("limit", "300"))
        except ValueError:
            limit = 300
        try:
            offset = int(params.get("offset", "0"))
        except ValueError:
            offset = 0
        data = backend.read_audit(
            limit=limit,
            offset=offset,
            event=params.get("event") or None,
            tool=params.get("tool") or None,
            ok=params.get("ok") if params.get("ok") in {"true", "false"} else None,
            query=params.get("q") or None,
        )
        return _json(data)

    routes = [
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/bootstrap", api_bootstrap, methods=["GET"]),
        Route("/api/state", api_state, methods=["GET"]),
        Route("/api/sessions", api_sessions_list, methods=["GET", "POST"]),
        Route("/api/sessions/{session_id}", api_session_detail, methods=["GET", "PATCH", "DELETE"]),
        Route("/api/sessions/{session_id}/restore", api_restore_session, methods=["POST"]),
        Route("/api/sessions/{session_id}/messages", api_send_message, methods=["POST"]),
        Route("/api/sessions/{session_id}/cancel", api_cancel, methods=["POST"]),
        Route("/api/sessions/{session_id}/retry", api_retry, methods=["POST"]),
        Route("/api/sessions/{session_id}/regenerate", api_regenerate, methods=["POST"]),
        Route("/api/sessions/{session_id}/events", api_events, methods=["GET"]),
        Route("/api/sessions/{session_id}/events/history", api_event_history, methods=["GET"]),
        Route("/api/sessions/{session_id}/export", api_export, methods=["GET"]),
        Route("/api/sessions/{session_id}/approval", api_approval, methods=["POST"]),
        Route("/api/settings", api_settings, methods=["GET", "PATCH"]),
        Route("/api/settings/api-key", api_api_key, methods=["POST", "DELETE"]),
        Route("/api/settings/write-gate", api_write_gate, methods=["POST"]),
        Route("/api/audit", api_audit, methods=["GET"]),
    ]

    if (UI_DIST / "index.html").is_file():
        routes.append(Mount("/", StaticFiles(directory=str(UI_DIST), html=True), name="ui"))
    else:

        async def missing_ui(_request: Request) -> HTMLResponse:
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><title>Linux Agent</title>"
                "<body style='font-family:sans-serif;padding:2rem'>"
                "<h2>Frontend is not built yet</h2>"
                "<p>Run <code>cd ui &amp;&amp; npm run build</code> first.</p></body>",
                status_code=503,
            )

        routes.append(Route("/", missing_ui, methods=["GET"]))

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(UISecurityMiddleware, token=token)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="linux-agent-ui",
        description="Local backend for the Linux Agent desktop UI.",
    )
    parser.add_argument("--host", choices=["127.0.0.1", "localhost", "::1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--token",
        default=os.environ.get("LINUX_AGENT_UI_TOKEN") or secrets.token_urlsafe(24),
        help="Per-launch token required in X-UI-Token (defaults to env or random).",
    )
    parser.add_argument("--open", action="store_true", help="Open the URL in the default browser.")
    args = parser.parse_args(argv)

    token = args.token
    app = create_app(token=token)
    display_host = "127.0.0.1" if args.host in {"127.0.0.1", "localhost"} else "[::1]"
    url = f"http://{display_host}:{args.port}/#token={token}"
    print(f"[linux-agent-ui] listening on {url}", file=sys.stderr, flush=True)

    if args.open:
        import webbrowser

        webbrowser.open(url)

    import uvicorn

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=2,
    )


if __name__ == "__main__":
    main()
