"""Minimal MQTT 3.1.1 broker for tests: accepts clients, acknowledges CONNECT/SUBSCRIBE/PING and
records every PUBLISH it receives. It does not forward messages."""

import socket
import struct
import threading
import time


def _read_exact(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


def _read_packet(sock):
    header = _read_exact(sock, 1)[0]
    length, shift = 0, 0
    while True:
        b = _read_exact(sock, 1)[0]
        length |= (b & 0x7F) << shift
        shift += 7
        if not b & 0x80:
            break
    return header, _read_exact(sock, length) if length else b""


class FakeBroker:
    def __init__(self):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen()
        self.port = self._srv.getsockname()[1]
        self.messages = []  # (topic, payload bytes)
        self._lock = threading.Lock()
        self._closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self._closed:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        try:
            while True:
                header, body = _read_packet(conn)
                kind = header >> 4
                if kind == 1:  # CONNECT
                    conn.sendall(b"\x20\x02\x00\x00")
                elif kind == 3:  # PUBLISH
                    qos = (header >> 1) & 3
                    tlen = struct.unpack(">H", body[:2])[0]
                    topic = body[2 : 2 + tlen].decode()
                    pos = 2 + tlen
                    if qos:
                        pid = body[pos : pos + 2]
                        pos += 2
                        conn.sendall((b"\x40\x02" if qos == 1 else b"\x50\x02") + pid)
                    with self._lock:
                        self.messages.append((topic, body[pos:]))
                elif kind == 6:  # PUBREL
                    conn.sendall(b"\x70\x02" + body[:2])
                elif kind == 8:  # SUBSCRIBE
                    pid, rest, granted = body[:2], body[2:], b""
                    while rest:
                        tlen = struct.unpack(">H", rest[:2])[0]
                        rest = rest[2 + tlen + 1 :]
                        granted += b"\x00"
                    conn.sendall(bytes([0x90, 2 + len(granted)]) + pid + granted)
                elif kind == 12:  # PINGREQ
                    conn.sendall(b"\xd0\x00")
                elif kind == 14:  # DISCONNECT
                    return
        except (ConnectionError, OSError):
            return
        finally:
            conn.close()

    def wait_for(self, topic, predicate=lambda payload: True, timeout=10):
        deadline = time.time() + timeout
        seen = 0
        while time.time() < deadline:
            with self._lock:
                msgs = self.messages[seen:]
                seen = len(self.messages)
            for t, p in msgs:
                if t == topic and predicate(p):
                    return p
            time.sleep(0.05)
        with self._lock:
            topics = sorted({t for t, _ in self.messages})
        raise TimeoutError(f"no message on {topic}; seen topics: {topics}")

    def wait_quiet(self, quiet=1.0, timeout=120):
        """Waits until no message arrived for `quiet` seconds (TeddyCloud publishes all settings on connect)."""
        deadline = time.time() + timeout
        last_count, last_change = -1, time.time()
        while time.time() < deadline:
            with self._lock:
                count = len(self.messages)
            if count != last_count:
                last_count, last_change = count, time.time()
            elif count and time.time() - last_change >= quiet:
                return count
            time.sleep(0.1)
        raise TimeoutError(f"broker still busy after {timeout} s ({last_count} messages)")

    def close(self):
        self._closed = True
        self._srv.close()
