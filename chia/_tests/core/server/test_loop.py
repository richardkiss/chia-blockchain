from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import ssl
from collections.abc import AsyncGenerator
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from chia_rs.sized_ints import uint16

from chia._tests.util.time_out_assert import time_out_assert
from chia.server.server import ssl_context_for_client, ssl_context_for_server
from chia.ssl.create_ssl import create_all_ssl
from chia.util.limited_listener import LimitedListener
from chia.util.network import WebServer


@contextlib.asynccontextmanager
async def client(host: str, port: int) -> AsyncGenerator[asyncio.StreamReader, None]:
    reader, writer = await asyncio.open_connection(host, int(port))
    try:
        yield reader
    finally:
        writer.close()
        with contextlib.suppress(ConnectionResetError):
            await writer.wait_closed()


@pytest.mark.anyio
async def test_limit_shared_across_addresses() -> None:
    class SendGreeting(asyncio.Protocol):
        def connection_made(self, transport: asyncio.BaseTransport) -> None:
            assert isinstance(transport, asyncio.WriteTransport)
            transport.write(b"ready")

    listener = await LimitedListener.start(
        "",
        0,
        SendGreeting,
        connection_limit=1,
        ssl_context=None,
        logger=logging.getLogger(__name__),
    )
    try:
        ports = {sock.family: sock.getsockname()[1] for sock in listener.sockets}
        if not {socket.AF_INET, socket.AF_INET6}.issubset(ports):
            pytest.skip("IPv4 and IPv6 listeners required")

        async with contextlib.AsyncExitStack() as clients:
            async with client("127.0.0.1", ports[socket.AF_INET]) as first:
                assert await asyncio.wait_for(first.readexactly(5), timeout=5) == b"ready"

                second = await clients.enter_async_context(client("::1", ports[socket.AF_INET6]))
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(second.readexactly(5), timeout=0.1)

            assert await asyncio.wait_for(second.readexactly(5), timeout=5) == b"ready"
    finally:
        await asyncio.wait_for(listener.stop(), timeout=5)


@pytest.fixture
def tls_contexts(tmp_path: Path) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    create_all_ssl(tmp_path, private_node_names=["full_node"], public_node_names=[])
    ssl_dir = tmp_path / "config" / "ssl"
    ca = ssl_dir / "ca" / "private_ca.crt"
    crt = ssl_dir / "full_node" / "private_full_node.crt"
    key = ssl_dir / "full_node" / "private_full_node.key"
    ca_key = ssl_dir / "ca" / "private_ca.key"
    return ssl_context_for_server(ca, ca_key, crt, key), ssl_context_for_client(ca, ca_key, crt, key)


@pytest.mark.anyio
async def test_pending_tls_handshake_reserves_slot(tls_contexts: tuple[ssl.SSLContext, ssl.SSLContext]) -> None:
    server_ssl, client_ssl = tls_contexts

    async def greet(request: web.Request) -> web.Response:
        return web.Response(text="ready")

    server = await WebServer.create(
        "127.0.0.1",
        uint16(0),
        routes=[web.get("/", greet)],
        ssl_context=server_ssl,
        connection_limit=1,
    )
    try:
        async with aiohttp.ClientSession() as session:

            async def request() -> str:
                async with session.get(server.url(), ssl=client_ssl) as response:
                    return await response.text()

            async with asyncio.TaskGroup() as group:
                async with client("127.0.0.1", server.listen_port):
                    pending = group.create_task(request())
                    with pytest.raises(TimeoutError):
                        await asyncio.wait_for(asyncio.shield(pending), timeout=0.1)
                assert await asyncio.wait_for(pending, timeout=5) == "ready"
    finally:
        server.close()
        await asyncio.wait_for(server.await_closed(), timeout=5)


@pytest.mark.anyio
@pytest.mark.parametrize("host", ["", "127.0.0.1"])
async def test_shutdown_while_waiting_to_accept(host: str) -> None:
    server = await WebServer.create(host, uint16(0), connection_limit=1)
    assert server._listener is not None
    sockets = list(server._listener.sockets)
    # Let the accept task wait for a client before shutting the listener down.
    await asyncio.sleep(0)
    server.close()
    await asyncio.wait_for(server.await_closed(), timeout=5)
    assert all(sock.fileno() == -1 for sock in sockets)


@pytest.mark.anyio
async def test_shutdown_during_tls_handshake(tls_contexts: tuple[ssl.SSLContext, ssl.SSLContext]) -> None:
    server_ssl, _ = tls_contexts
    server = await WebServer.create("127.0.0.1", uint16(0), ssl_context=server_ssl, connection_limit=1)
    listener = server._listener
    assert listener is not None
    try:
        async with client("127.0.0.1", server.listen_port) as reader:
            await time_out_assert(5, lambda: len(listener._connecting), 1)
            server.close()
            await asyncio.wait_for(server.await_closed(), timeout=5)
            with contextlib.suppress(ConnectionResetError):
                assert await asyncio.wait_for(reader.read(), timeout=5) == b""
    finally:
        if server._close_task is None:
            server.close()
            await asyncio.wait_for(server.await_closed(), timeout=5)
