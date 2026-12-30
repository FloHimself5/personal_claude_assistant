"""The emulator's only way out: an HTTP proxy that knows the demo server and nothing else.

Requests to the demo server are passed on. Everything else (map tiles, Google services) is accepted and never
answered, so no picture can show live data or a real map; the app then draws a route by itself."""

from __future__ import annotations

import socket
import threading


class QuietProxy:
    def __init__(self, demo_port: int) -> None:
        self.demo_port = demo_port
        self.held: list[socket.socket] = []
        """Connections to anywhere else: kept open, never answered."""
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._server.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._server.close()
        for conn in self.held:
            conn.close()

    @property
    def _origin(self) -> bytes:
        return f" http://127.0.0.1:{self.demo_port}/".encode()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            first = conn.recv(65536)
        except OSError:
            conn.close()
            return
        if self._origin not in first.split(b"\r\n", 1)[0]:
            self.held.append(conn)
            return
        try:
            upstream = socket.create_connection(("127.0.0.1", self.demo_port))
        except OSError:
            conn.close()
            return
        threading.Thread(target=self._pump, args=(upstream, conn, False), daemon=True).start()
        upstream.sendall(first.replace(self._origin, b" /"))
        self._pump(conn, upstream, True)

    def _pump(self, src: socket.socket, dst: socket.socket, requests: bool) -> None:
        """Copy until one side closes; a proxy request line (`GET http://host/path`) becomes a normal one."""
        try:
            while data := src.recv(65536):
                dst.sendall(data.replace(self._origin, b" /") if requests else data)
        except OSError:
            pass
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
