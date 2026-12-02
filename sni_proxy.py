#!/usr/bin/env python3
"""Local HTTP CONNECT proxy for Antigravity. Gate connections use only listed relays."""

import argparse
import errno
import logging
import logging.handlers
import os
import select
import selectors
import socket
import threading
import time
from urllib.parse import urlsplit


LISTEN_HOST = os.environ.get("AG_SNI_PROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("AG_SNI_PROXY_PORT", "53128"))
GATE_HOSTS = {
    "daily-cloudcode-pa.googleapis.com",
    "cloudcode-pa.googleapis.com",
    "aicode.googleapis.com",
}
# GeoHide EU relay addresses. No lookup of a gate hostname is needed.
RELAYS = (
    "5.175.161.40", "45.13.237.213", "37.221.93.141", "31.25.239.132",
    "143.20.64.192", "5.175.161.3", "37.221.93.128",
)
FIRST_CONNECT_BUDGET = 2.4
CONNECT_STAGGER = 0.13
CONNECT_TIMEOUT = 1.5
HELLO_TIMEOUT = 3.0
ATTEMPT_BUDGET = 14.0
COOLDOWN = 60.0
IDLE_TIMEOUT = 300
HEADER_LIMIT = 16384
LOG = logging.getLogger("antigravity.sni_proxy")
ESTABLISHED = b"HTTP/1.1 200 Connection Established\r\n\r\n"


class RelayPool:
    def __init__(self, addresses):
        self.addresses = tuple(addresses)
        self.next_index = 0
        self.preferred = None
        self.cool_until = {}
        self.lock = threading.Lock()

    def candidates(self):
        with self.lock:
            i = self.next_index
            self.next_index = (i + 1) % len(self.addresses)
            rotated = self.addresses[i:] + self.addresses[:i]
            now = time.monotonic()
            # Healthy nodes first; if all are cooling, try the oldest failure first.
            return sorted(rotated, key=lambda ip: (max(now, self.cool_until.get(ip, 0)), ip != self.preferred))

    def succeeded(self, ip):
        with self.lock:
            self.preferred = ip
            self.cool_until.pop(ip, None)

    def failed(self, ip, stage):
        with self.lock:
            self.cool_until[ip] = time.monotonic() + COOLDOWN
            if self.preferred == ip:
                self.preferred = None
        LOG.info("relay=%s stage=%s outcome=failed", ip, stage)


POOLS = {host: RelayPool(RELAYS) for host in GATE_HOSTS}


def status(client, code):
    client.sendall(b"HTTP/1.1 " + code + b"\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")


def read_request(client):
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = client.recv(min(4096, HEADER_LIMIT - len(data)))
        if not chunk:
            raise ValueError("incomplete CONNECT header")
        data.extend(chunk)
    header, _, payload = data.partition(b"\r\n\r\n")
    fields = header.split(b"\r\n", 1)[0].split()
    if len(fields) < 2 or fields[0].upper() != b"CONNECT":
        raise NotImplementedError
    target = urlsplit("//" + fields[1].decode("ascii"))
    if not target.hostname or target.username is not None or target.path or target.query or target.fragment:
        raise ValueError("invalid CONNECT authority")
    port = target.port if target.port is not None else 443
    if port == 0:
        raise ValueError("invalid CONNECT port")
    return target.hostname.lower().rstrip("."), port, bytes(payload)


def complete_hello(record):
    """True only for a complete, standalone, non-early-data TLS ClientHello."""
    if len(record) < 9 or record[:2] != b"\x16\x03" or record[2] > 3:
        return False
    if int.from_bytes(record[3:5], "big") != len(record) - 5:
        return False
    if record[5] != 1 or int.from_bytes(record[6:9], "big") != len(record) - 9:
        return False
    body = memoryview(record)[9:]
    if len(body) < 41 or body[0] != 3 or body[1] > 3 or body[34] > 32:
        return False
    index = 35 + body[34]
    cipher_size = int.from_bytes(body[index:index + 2], "big")
    if cipher_size < 2 or cipher_size % 2:
        return False
    index += 2 + cipher_size
    if index >= len(body) or not body[index]:
        return False
    index += 1 + body[index]
    if index == len(body):
        return True
    if index + 2 > len(body) or int.from_bytes(body[index:index + 2], "big") != len(body) - index - 2:
        return False
    index += 2
    while index < len(body):
        if index + 4 > len(body) or int.from_bytes(body[index:index + 2], "big") == 42:
            return False
        index += 4 + int.from_bytes(body[index + 2:index + 4], "big")
    return index == len(body)


def first_flight(client, buffered):
    """Separate a retryable handshake record from bytes that must be sent only once."""
    data = bytearray(buffered)
    def fill(size):
        while len(data) < size:
            chunk = client.recv(size - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
    fill(1)
    if data[0] != 22:
        return None, bytes(data)
    fill(5)
    length = int.from_bytes(data[3:5], "big")
    if data[1] != 3 or data[2] > 3 or not 4 <= length <= 16384:
        return None, bytes(data)
    end = 5 + length
    fill(end)
    record = bytes(data[:end])
    if complete_hello(record):
        return record, bytes(data[end:])
    return None, bytes(data)


def pump(client, upstream, pending):
    # Once application bytes are forwarded, an interrupted stream belongs to
    # the application. Never replay an established tunnel onto another relay.
    client.settimeout(IDLE_TIMEOUT)
    upstream.settimeout(IDLE_TIMEOUT)
    if pending:
        upstream.sendall(pending)
    while True:
        ready, _, _ = select.select([client, upstream], [], [], IDLE_TIMEOUT)
        if not ready:
            return
        for source in ready:
            chunk = source.recv(65536)
            if not chunk:
                return
            peer = upstream if source is client else client
            peer.sendall(chunk)


def start_connect(ip, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setblocking(False)
        return sock, sock.connect_ex((ip, port))
    except OSError:
        sock.close()
        raise


def race_relays(pool, deadline, port=443):
    """Race the first TCP connection. Return the winner and unexcluded alternatives."""
    addresses = pool.candidates()
    pending = {}
    failed = set()
    index = 0
    next_start = 0
    in_progress = (errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK, errno.EINTR)

    def winner(ip, sock):
        sock.setblocking(True)
        return ip, sock, [other for other in addresses if other != ip and other not in failed]

    with selectors.DefaultSelector() as selector:
        try:
            while index < len(addresses) or pending:
                now = time.monotonic()
                if now >= deadline:
                    break
                if index < len(addresses) and (not pending or now >= next_start):
                    ip = addresses[index]
                    index += 1
                    try:
                        sock, err = start_connect(ip, port)
                    except OSError:
                        failed.add(ip)
                        pool.failed(ip, "connect")
                        continue
                    if err == 0:
                        return winner(ip, sock)
                    if err not in in_progress:
                        sock.close()
                        failed.add(ip)
                        pool.failed(ip, "connect")
                        continue
                    pending[sock] = ip
                    selector.register(sock, selectors.EVENT_WRITE)
                    next_start = now + CONNECT_STAGGER
                wake = min(deadline, next_start) if index < len(addresses) else deadline
                for key, _ in selector.select(max(0, wake - time.monotonic())):
                    sock = key.fileobj
                    ip = pending[sock]
                    selector.unregister(sock)
                    if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                        del pending[sock]
                        return winner(ip, sock)
                    del pending[sock]
                    sock.close()
                    failed.add(ip)
                    pool.failed(ip, "connect")
            for ip in pending.values():
                pool.failed(ip, "connect-timeout")
            return None, None, []
        finally:
            # An outstanding slower connection must not survive a winning attempt.
            for sock in pending:
                sock.close()


def gate_connections(pool, deadline):
    ip, sock, alternatives = race_relays(pool, min(deadline, time.monotonic() + FIRST_CONNECT_BUDGET))
    if sock is None:
        return
    yield ip, sock
    # After CONNECT succeeds the HTTP forwarder's short deadline no longer applies.
    for ip in alternatives:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            upstream = socket.create_connection((ip, 443), min(CONNECT_TIMEOUT, remaining))
        except OSError:
            pool.failed(ip, "connect")
            continue
        yield ip, upstream


def first_tls_response(upstream, deadline):
    """Keep an initial plaintext fatal alert from being committed to the client."""
    def receive(limit):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        upstream.settimeout(remaining)
        data = upstream.recv(limit)
        if not data:
            raise ConnectionError("EOF before initial TLS response")
        return data

    reply = receive(65536)
    if reply[0] not in (21, 22):
        return reply, False, False
    while len(reply) < 5:
        reply += receive(5 - len(reply))
    if reply[1] != 3 or reply[2] > 3:
        return reply, False, False
    size = int.from_bytes(reply[3:5], "big")
    if reply[0] == 21 and size == 2:
        while len(reply) < 7:
            reply += receive(7 - len(reply))
        return reply, reply[5] == 2, False
    if reply[0] == 22 and size >= 4:
        while len(reply) < 6:
            reply += receive(6 - len(reply))
        # ServerHello (including TLS 1.3 HelloRetryRequest) is a positive signal.
        return reply, False, reply[5] == 2
    return reply, False, False


def gate_tunnel(client, buffered, pool):
    deadline = time.monotonic() + ATTEMPT_BUDGET
    established = False
    hello = None
    for ip, upstream in gate_connections(pool, deadline):
        with upstream:
            if not established:
                client.sendall(ESTABLISHED)
                established = True
                hello, buffered = first_flight(client, buffered)
            if hello is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                upstream.settimeout(min(HELLO_TIMEOUT, remaining))
                try:
                    upstream.sendall(hello)
                    reply, fatal, server_hello = first_tls_response(upstream, min(deadline, time.monotonic() + HELLO_TIMEOUT))
                except OSError:
                    pool.failed(ip, "initial-tls-response")
                    continue
                if fatal:
                    pool.failed(ip, "initial-tls-fatal-alert")
                    continue
                if server_hello:
                    pool.succeeded(ip)
                # This is the commit point: no retry after delivering server data.
                client.sendall(reply)
            LOG.info("relay=%s stage=tunnel outcome=selected", ip)
            pump(client, upstream, buffered)
            return
    # After a CONNECT 200, the only valid failure signal is a closed tunnel.
    if not established:
        status(client, b"502 Bad Gateway")


def handle_client(client):
    with client:
        client.settimeout(10)
        try:
            try:
                host, port, payload = read_request(client)
            except NotImplementedError:
                status(client, b"405 Method Not Allowed")
                return
            except ValueError:
                status(client, b"400 Bad Request")
                return
            if host in GATE_HOSTS:
                if port != 443:
                    status(client, b"403 Forbidden")
                    return
                gate_tunnel(client, payload, POOLS[host])
                return
            try:
                upstream = socket.create_connection((host, port), 8.0)
            except OSError:
                status(client, b"502 Bad Gateway")
                return
            with upstream:
                client.sendall(ESTABLISHED)
                pump(client, upstream, payload)
        except (EOFError, OSError):
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=LISTEN_PORT)
    parser.add_argument("--log-file", help="Write relay events to a bounded rotating log")
    args = parser.parse_args()
    if args.log_file:
        handler = logging.handlers.RotatingFileHandler(args.log_file, maxBytes=524288, backupCount=2, encoding="utf-8")
    else:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.INFO)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((LISTEN_HOST, args.port))
        server.listen(128)
        while True:
            client, _ = server.accept()
            threading.Thread(target=handle_client, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
