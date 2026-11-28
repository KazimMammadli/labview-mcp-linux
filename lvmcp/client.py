"""Send one request to Bridge.vi and return its reply text."""
import os
import socket
import threading

_lock = threading.Lock()  # Bridge.vi serves one connection at a time


def send(verb: str, vi_path: str = "", arg1: str = "", arg2: str = "", arg3: str = "",
         *, host: str = "127.0.0.1", port: int = 6340, timeout: float | None = None) -> str:
    timeout = timeout or float(os.environ.get("LVMCP_TIMEOUT", "30"))  # long Gateway calls: raise it
    fields = (verb, vi_path, arg1, arg2, arg3)
    if any("\r" in f or "\n" in f for f in fields):
        raise ValueError("fields must not contain line breaks")
    request = "".join(f + "\r\n" for f in fields).encode()
    with _lock:
        try:
            with socket.create_connection((host, port), timeout=timeout) as s:
                s.sendall(request)
                chunks = []
                while chunk := s.recv(65536):
                    chunks.append(chunk)
        except ConnectionRefusedError:
            return f"ERROR: Bridge.vi not reachable on {host}:{port} (is LabVIEW running Bridge.vi?)"
        except TimeoutError:
            return f"ERROR: timeout after {timeout} s waiting for Bridge.vi (the request may still run in LabVIEW)"
    return b"".join(chunks).decode("utf-8", errors="replace")
