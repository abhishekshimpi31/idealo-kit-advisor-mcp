import asyncio
import json
import webbrowser
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx2
from pydantic import AnyUrl
from mcp import ClientSession
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider, TokenStorage
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from mcp.shared.exceptions import MCPError

import config
from logger import get_logger

log = get_logger(__name__)


class FileTokenStorage(TokenStorage):
    """Persists OAuth tokens locally so you only log in once."""

    def __init__(self, path: Path):
        self.path = path
        self._data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _save(self) -> None:
        self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    async def get_tokens(self) -> OAuthToken | None:
        raw = self._data.get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._data["tokens"] = tokens.model_dump(mode="json")
        self._save()
        log.info("Saved OAuth tokens to %s", self.path)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        raw = self._data.get("client_info")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._data["client_info"] = client_info.model_dump(mode="json")
        self._save()
        log.info("Saved OAuth client info to %s", self.path)


def _wait_for_oauth_callback() -> AuthorizationCodeResult:
    result: dict[str, str | None] = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            params = parse_qs(urlparse(self.path).query)
            result["code"] = params.get("code", [None])[0]
            result["state"] = params.get("state", [None])[0]
            result["iss"] = params.get("iss", [None])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Login successful! You can close this tab.")

        def log_message(self, format, *args):
            pass  # Silence default HTTPServer stderr output

    log.info("Waiting for OAuth callback on %s", config.OAUTH_REDIRECT_URI)
    server = HTTPServer(("localhost", config.OAUTH_CALLBACK_PORT), CallbackHandler)
    server.handle_request()
    log.info("OAuth callback received.")
    return AuthorizationCodeResult(
        code=result["code"],
        state=result["state"],
        iss=result["iss"],
    )


async def _log_request(request: httpx2.Request) -> None:
    log.info("--> HTTP %s %s", request.method, request.url)


async def _log_response(response: httpx2.Response) -> None:
    await response.aread()
    log.info("<-- HTTP %s %s %s", response.status_code, response.request.method, response.request.url)
    if response.status_code >= 400:
        log.error("HTTP Error Body: %s", response.text)


@asynccontextmanager
async def idealo_session():
    """Reusable async context manager for an authenticated idealo MCP session."""

    async def redirect_handler(auth_url: str) -> None:
        log.info("Opening browser for idealo OAuth login: %s", auth_url)
        webbrowser.open(auth_url)

    async def callback_handler() -> AuthorizationCodeResult:
        return await asyncio.to_thread(_wait_for_oauth_callback)

    oauth_auth = OAuthClientProvider(
        server_url=config.IDEALO_MCP_URL,
        client_metadata=OAuthClientMetadata(
            client_name=config.OAUTH_CLIENT_NAME,
            redirect_uris=[AnyUrl(config.OAUTH_REDIRECT_URI)],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
        ),
        storage=FileTokenStorage(config.TOKEN_FILE),
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )

    timeout = httpx2.Timeout(config.HTTP_TIMEOUT, read=config.HTTP_READ_TIMEOUT)
    async with httpx2.AsyncClient(
        auth=oauth_auth,
        timeout=timeout,
        event_hooks={"request": [_log_request], "response": [_log_response]},
    ) as http_client:
        log.info("Connecting to idealo MCP at %s", config.IDEALO_MCP_URL)
        async with streamable_http_client(
            config.IDEALO_MCP_URL, http_client=http_client
        ) as (read, write, *_):
            async with ClientSession(read, write) as session:
                try:
                    log.info("Initializing MCP session...")
                    await session.initialize()
                    log.info("MCP session initialized successfully.")
                except MCPError as exc:
                    log.error(
                        "MCP initialization failed | code=%s | message=%s | data=%s",
                        getattr(exc, "code", None),
                        exc,
                        getattr(exc, "data", None),
                    )
                    raise
                yield session