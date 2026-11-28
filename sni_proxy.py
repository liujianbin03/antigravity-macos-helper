#!/usr/bin/env python3
"""
Local HTTP CONNECT SNI Proxy for Google Antigravity on macOS.
Routes only Google AI gate hosts through unblocking SNI proxy nodes
while passing all other domains directly.
"""
import os
import select
import socket
import struct
import threading

LISTEN_HOST = os.environ.get("AG_SNI_PROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("AG_SNI_PROXY_PORT", "53128"))

GATE_HOSTS = {
    "daily-cloudcode-pa.googleapis.com",
    "cloudcode-pa.googleapis.com",
    "aicode.googleapis.com",
}

UNBLOCK_IPS = [
    "5.175.161.40",
    "45.13.237.213",
    "37.221.93.141",
    "31.25.239.132",
    "143.20.64.192",
    "5.175.161.3",
    "37.221.93.128",
]


def resolve_unblock_ips(host: str) -> list[str]:
    try:
        qname = b"".join(bytes([len(p)]) + p.encode() for p in host.split(".")) + b"\x00"
        query = struct.pack(">HHHHHH", 0x4321, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2.0)
        s.sendto(query, ("5.175.161.3", 53))
        data, _ = s.recvfrom(1024)
        s.close()
        ips = []
        for i in range(len(data) - 14):
            if data[i : i + 4] == b"\x00\x01\x00\x01" and data[i + 8 : i + 10] == b"\x00\x04":
                ip = socket.inet_ntoa(data[i + 10 : i + 14])
                if not ip.startswith(("172.217.", "142.250.", "142.251.")):
                    ips.append(ip)
        if ips:
            return ips
    except Exception:
        pass
    return UNBLOCK_IPS


def connect_upstream(host: str, port: int) -> socket.socket:
    if host.lower() in GATE_HOSTS and port == 443:
        for ip in resolve_unblock_ips(host.lower()):
            try:
                return socket.create_connection((ip, port), timeout=3.5)
            except Exception:
                continue
    return socket.create_connection((host, port), timeout=8.0)


def pipe_sockets(a: socket.socket, b: socket.socket) -> None:
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 300.0)
            if not r:
                break
            for sock in r:
                other = b if sock is a else a
                data = sock.recv(65536)
                if not data:
                    return
                other.sendall(data)
    except Exception:
        pass
    finally:
        for s in (a, b):
            try:
                s.close()
            except Exception:
                pass


def handle_client(client: socket.socket) -> None:
    try:
        client.settimeout(10.0)
        req = b""
        while b"\r\n\r\n" not in req and len(req) < 16384:
            chunk = client.recv(4096)
            if not chunk:
                client.close()
                return
            req += chunk
        first_line = req.split(b"\r\n", 1)[0].decode("latin1", errors="ignore")
        parts = first_line.split()
        if len(parts) < 2 or parts[0].upper() != "CONNECT":
            client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\n\r\n")
            client.close()
            return
        host_port = parts[1]
        if ":" in host_port:
            host, port_s = host_port.rsplit(":", 1)
            port = int(port_s)
        else:
            host, port = host_port, 443
        upstream = connect_upstream(host, port)
        client.settimeout(None)
        upstream.settimeout(None)
        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        pipe_sockets(client, upstream)
    except Exception:
        try:
            client.close()
        except Exception:
            pass


def main() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((LISTEN_HOST, LISTEN_PORT))
    server.listen(128)
    while True:
        client, _ = server.accept()
        threading.Thread(target=handle_client, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
