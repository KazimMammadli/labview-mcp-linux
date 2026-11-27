import socket
import threading
import time

import pytest

from lvmcp.client import send


class FakeBridge:
    """Accepts connections; reads the 5 request lines, then runs `reply`."""

    def __init__(self, reply):
        self.reply = reply
        self.requests = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            # one thread per connection, so only the client lock can serialize calls
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            data = b""
            while data.count(b"\r\n") < 5:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            self.requests.append(data)
            self.reply(conn)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_frames_five_crlf_lines():
    b = FakeBridge(lambda c: c.sendall(b"pong"))
    assert send("ping", port=b.port) == "pong"
    assert b.requests == [b"ping\r\n\r\n\r\n\r\n\r\n"]


def test_reads_until_eof():
    b = FakeBridge(lambda c: c.sendall(b"x" * 200_000))
    assert len(send("analyze", "/a.vi", port=b.port)) == 200_000


def test_rejects_newline():
    with pytest.raises(ValueError):
        send("place", arg1="a\nb")


def test_refused_returns_error_text():
    port = free_port()
    assert send("ping", port=port).startswith(f"ERROR: Bridge.vi not reachable on 127.0.0.1:{port}")


def test_timeout_returns_error_text():
    b = FakeBridge(lambda c: time.sleep(2))
    out = send("ping", port=b.port, timeout=0.5)
    assert out.startswith("ERROR: timeout") and "may still run" in out


def test_calls_are_serialized():
    active = {"now": 0, "max": 0}

    def slow(conn):
        active["now"] += 1
        active["max"] = max(active["max"], active["now"])
        time.sleep(0.2)
        active["now"] -= 1
        conn.sendall(b"ok")

    b = FakeBridge(slow)
    threads = [threading.Thread(target=send, args=("ping",), kwargs={"port": b.port}) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(b.requests) == 3
    assert active["max"] == 1


def test_utf8_path_sent_unchanged():
    b = FakeBridge(lambda c: c.sendall("ok é".encode()))
    assert send("analyze", "/home/user/Projects/test é.vi", port=b.port) == "ok é"
    assert "test é.vi".encode() in b.requests[0]
