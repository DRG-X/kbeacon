"""Client snippets and HTTP boundary for the read-only MCP server."""

import json
import os
import secrets
from argparse import Namespace
from ipaddress import ip_address

import uvicorn
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from lens_cli.connection import LOOPBACK, Api
from lens_cli.mcp_tools import create_mcp


def client_config(client: str) -> str:
    if client == "codex":
        return '[mcp_servers.roslens]\ncommand = "roslens"\nargs = ["mcp"]'
    if client == "claude-code":
        return "claude mcp add --transport stdio roslens -- roslens mcp"
    launch = {"command": "roslens", "args": ["mcp"]}
    if client == "vscode":
        return json.dumps(
            {"servers": {"roslens": {"type": "stdio", **launch}}}, indent=2
        )
    if client in {"cursor", "claude-desktop"}:
        return json.dumps({"mcpServers": {"roslens": launch}}, indent=2)
    raise ValueError("Choose a client with roslens mcp install --client")


def http_app(
    api: Api, source: str | None, host: str, port: int, token: str | None
) -> ASGIApp:
    remote = host not in LOOPBACK
    if remote and not token:
        raise ValueError("Set ROSLENS_MCP_TOKEN for a non-loopback bind")
    if token is not None and (
        not token.isascii() or not token.isprintable() or not token or " " in token
    ):
        raise ValueError(
            "ROSLENS_MCP_TOKEN must be nonempty printable ASCII without spaces"
        )

    service = create_mcp(api, source)
    if remote:
        address = ip_address(host)
        if address.is_unspecified or address.is_multicast or "%" in host:
            raise ValueError("Choose one specific interface address for MCP")
        literal = f"[{address}]" if address.version == 6 else str(address)
        service.settings.transport_security = TransportSecuritySettings(
            allowed_hosts=[f"{literal}:{port}"], allowed_origins=[]
        )
    app = service.streamable_http_app()
    if token is None:
        return app
    expected = b"Bearer " + token.encode("ascii")

    async def protected(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Request(scope).headers.getlist("authorization")
            if len(headers) != 1 or not secrets.compare_digest(
                headers[0].encode("latin1"), expected
            ):
                response = Response(
                    status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
                await response(scope, receive, send)
                return
        await app(scope, receive, send)

    return protected


def run_mcp(args: Namespace, api: Api) -> None:
    if args.mcp_action == "install":
        if (
            args.host
            or args.port
            or args.workspace_root
            or args.source
            or args.transport != "stdio"
        ):
            raise ValueError(
                "Install prints a basic stdio config. Set server options in the client."
            )
        print(client_config(args.client))
        return
    if args.client:
        raise ValueError("--client requires roslens mcp install")
    if args.transport == "stdio":
        if args.host or args.port:
            raise ValueError("--host and --port require --transport streamable-http")
        create_mcp(api, args.source, workspace_root=args.workspace_root).run(
            transport="stdio"
        )
        return
    if args.workspace_root:
        raise ValueError("Workspace patch previews require MCP stdio")
    host = args.host or "127.0.0.1"
    port = args.port or 8000
    app = http_app(api, args.source, host, port, os.environ.get("ROSLENS_MCP_TOKEN"))
    uvicorn.run(app, host=host, port=port, proxy_headers=False, access_log=False)
