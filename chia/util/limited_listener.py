from __future__ import annotations

import asyncio
import errno
import logging
import os
import selectors
import socket
import ssl
from collections.abc import Callable
from functools import partial
from typing import final

from chia.util.task_referencer import create_referenced_task


@final
class _Connection(asyncio.Protocol):
    def __init__(self, protocol: asyncio.Protocol, release_slot: Callable[[], None]) -> None:
        self._protocol = protocol
        self._release_slot: Callable[[], None] | None = release_slot

    def release(self) -> None:
        if self._release_slot is not None:
            self._release_slot()
            self._release_slot = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._protocol.connection_made(transport)

    def connection_lost(self, exc: Exception | None) -> None:
        try:
            self._protocol.connection_lost(exc)
        finally:
            self.release()

    def data_received(self, data: bytes) -> None:
        self._protocol.data_received(data)

    def eof_received(self) -> bool | None:
        return self._protocol.eof_received()

    def pause_writing(self) -> None:
        self._protocol.pause_writing()

    def resume_writing(self) -> None:
        self._protocol.resume_writing()


@final
class LimitedListener:
    """Limit accepted sockets, including connections completing TLS handshakes."""

    def __init__(
        self,
        sockets: list[socket.socket],
        protocol_factory: Callable[[], asyncio.Protocol],
        connection_limit: int,
        ssl_context: ssl.SSLContext | None,
        logger: logging.Logger,
    ) -> None:
        self.sockets = sockets
        self._protocol_factory = protocol_factory
        self._ssl_context = ssl_context
        self._log = logger
        self._slots = asyncio.BoundedSemaphore(connection_limit)
        self._connecting: set[asyncio.Task[None]] = set()
        self._wake_reader: socket.socket | None = None
        self._wake_writer: socket.socket | None = None
        self._selector: selectors.BaseSelector | None = None
        if len(sockets) > 1:
            self._selector = selectors.DefaultSelector()
            try:
                self._wake_reader, self._wake_writer = socket.socketpair()
                self._selector.register(self._wake_reader, selectors.EVENT_READ)
                for listener in sockets:
                    self._selector.register(listener, selectors.EVENT_READ)
            except BaseException:
                self._close_selector()
                raise
        self._accepting = create_referenced_task(self._accept())

    @classmethod
    async def start(
        cls,
        host: str,
        port: int,
        protocol_factory: Callable[[], asyncio.Protocol],
        connection_limit: int,
        ssl_context: ssl.SSLContext | None,
        logger: logging.Logger,
        backlog: int = 128,
    ) -> LimitedListener:
        if connection_limit < 1:
            raise ValueError("connection_limit must be positive")

        loop = asyncio.get_running_loop()
        addresses = await loop.getaddrinfo(host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
        sockets: list[socket.socket] = []
        try:
            for family, kind, proto, _, address in dict.fromkeys(addresses):
                try:
                    listener = socket.socket(family, kind, proto)
                except OSError:
                    continue
                try:
                    if os.name == "posix":
                        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    if family == socket.AF_INET6:
                        listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    listener.bind(address)
                    listener.listen(backlog)
                    listener.setblocking(False)
                except OSError as error:
                    listener.close()
                    if error.errno == errno.EADDRNOTAVAIL:
                        continue
                    raise
                sockets.append(listener)
            if not sockets:
                raise OSError(f"Could not bind any address for {host!r}:{port}")
            return cls(sockets, protocol_factory, connection_limit, ssl_context, logger)
        except BaseException:
            for listener in sockets:
                listener.close()
            raise

    def _close_selector(self) -> None:
        if self._selector is not None:
            self._selector.close()
        if self._wake_reader is not None:
            self._wake_reader.close()
        if self._wake_writer is not None:
            self._wake_writer.close()

    async def _next_listener(self) -> socket.socket:
        if self._selector is None:
            return self.sockets[0]
        # Choose a readable socket before accepting to avoid reserving slots for idle addresses.
        # The selector runs in a thread so this also works with Windows' proactor loop.
        while True:
            ready = create_referenced_task(asyncio.to_thread(self._selector.select))
            try:
                readable = await asyncio.shield(ready)
            finally:
                await ready
            ready_sockets = {key.fileobj for key, _ in readable}
            if self._wake_reader in ready_sockets:
                raise asyncio.CancelledError
            for index, listener in enumerate(self.sockets):
                if listener in ready_sockets:
                    # Rotate the last listener to keep both address families moving.
                    self.sockets.append(self.sockets.pop(index))
                    return listener

    async def _accept(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await self._slots.acquire()
            try:
                listener = await self._next_listener()
                sock, _ = await loop.sock_accept(listener)
            except asyncio.CancelledError:
                self._slots.release()
                raise
            except OSError:
                self._slots.release()
                self._log.warning("Error accepting a connection", exc_info=True)
                await asyncio.sleep(1)
                continue
            try:
                connection = _Connection(self._protocol_factory(), self._slots.release)
            except Exception:
                sock.close()
                self._slots.release()
                self._log.exception("Error creating a protocol for an accepted connection")
                continue
            task = create_referenced_task(self._connect(sock, connection))
            self._connecting.add(task)
            task.add_done_callback(partial(self._connection_done, sock, connection))

    async def _connect(self, sock: socket.socket, connection: _Connection) -> None:
        try:
            await asyncio.get_running_loop().connect_accepted_socket(
                lambda: connection,
                sock,
                ssl=self._ssl_context,
                ssl_handshake_timeout=30 if self._ssl_context is not None else None,
            )
        except Exception:
            sock.close()
            connection.release()
            self._log.debug("Error setting up an accepted connection", exc_info=True)

    def _connection_done(self, sock: socket.socket, connection: _Connection, task: asyncio.Task[None]) -> None:
        self._connecting.discard(task)
        if task.cancelled():
            sock.close()
            connection.release()

    async def stop(self) -> None:
        if self._wake_writer is not None:
            self._wake_writer.close()
        self._accepting.cancel()
        try:
            await asyncio.gather(self._accepting, return_exceptions=True)
        finally:
            self._close_selector()
            for listener in self.sockets:
                listener.close()
            connecting = list(self._connecting)
            for task in connecting:
                task.cancel()
            await asyncio.gather(*connecting, return_exceptions=True)
