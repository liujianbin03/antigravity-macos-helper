import errno
import socket
import ssl
import threading
import time
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import sni_proxy as proxy


GATE = 'DAILY-CLOUDCODE-PA.GOOGLEAPIS.COM.:443'
NODES = ('192.0.2.1', '192.0.2.2')


def request(host):
    return ('CONNECT {} HTTP/1.1\r\n\r\n'.format(host)).encode('ascii')


def client_hello():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = context.wrap_bio(incoming, outgoing, server_hostname='example.com')
    with unittest.TestCase().assertRaises(ssl.SSLWantReadError):
        client.do_handshake()
    return outgoing.read()


def read_n(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(size - len(result))
        if not chunk:
            break
        result.extend(chunk)
    return bytes(result)


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.pools = {host: proxy.RelayPool(NODES) for host in proxy.GATE_HOSTS}
        self.stack.enter_context(patch.object(proxy, 'POOLS', self.pools))
        self.stack.enter_context(patch.object(proxy, 'HELLO_TIMEOUT', 0.1))

    def pair(self):
        a, b = socket.socketpair()
        for s in (a, b):
            s.settimeout(2)
            self.addCleanup(s.close)
        return a, b

    def start(self, outcomes):
        self.calls = []
        def dial(endpoint, timeout):
            self.calls.append(endpoint)
            outcome = next(outcomes_iter)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        outcomes_iter = iter(outcomes)
        self.stack.enter_context(patch.object(proxy.socket, 'create_connection', side_effect=dial))
        def start_connect(ip, port):
            return dial((ip, port), None), 0
        self.stack.enter_context(patch.object(proxy, 'start_connect', side_effect=start_connect))
        client, service = self.pair()
        self.worker = threading.Thread(target=proxy.handle_client, args=(service,), daemon=True)
        self.worker.start()
        return client

    def finish(self, client):
        client.close()
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())

    def blocked_socket(self):
        candidate, remote = self.pair()
        candidate.setblocking(False)
        data = bytes(65536)
        # Keep the descriptor non-writable until a real peer reads from it.
        try:
            while True:
                candidate.send(data)
        except BlockingIOError:
            pass
        return candidate

    def test_fast_last_candidate_wins_with_six_stalled(self):
        candidates = ['192.0.2.' + str(i) for i in range(1,8)]
        stalls = [self.blocked_socket() for _ in candidates[:-1]]
        winner, _ = self.pair()
        outcomes = [(s, errno.EINPROGRESS) for s in stalls] + [(winner, 0)]
        with patch.object(proxy, 'CONNECT_STAGGER', 0.005), patch.object(proxy, 'start_connect', side_effect=outcomes) as connect:
            start = time.monotonic()
            actual_ip, actual_sock, rest = proxy.race_relays(proxy.RelayPool(candidates), start + 0.5)
        self.assertLess(time.monotonic() - start, 0.5)
        self.assertEqual(connect.call_count, 7)
        self.assertIs(actual_sock, winner)
        self.assertTrue(winner.getblocking())
        self.assertEqual(actual_ip, candidates[-1])
        self.assertEqual(rest, candidates[:-1])
        self.assertTrue(all(s.fileno() == -1 for s in stalls))

    def test_global_deadline_closes_every_pending_socket(self):
        stalls = [self.blocked_socket() for _ in NODES]
        outcomes = [(s, errno.EINPROGRESS) for s in stalls]
        with patch.object(proxy, 'CONNECT_STAGGER', 0.001), patch.object(proxy, 'start_connect', side_effect=outcomes):
            start = time.monotonic()
            self.assertEqual(proxy.race_relays(proxy.RelayPool(NODES), start + 0.05), (None, None, []))
        self.assertLess(time.monotonic() - start, 0.4)
        self.assertTrue(all(s.fileno() == -1 for s in stalls))

    def test_actual_nonblocking_tcp_connect(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(('127.0.0.1',0))
            server.listen()
            ip, connected, rest = proxy.race_relays(proxy.RelayPool(['127.0.0.1']), time.monotonic()+1, server.getsockname()[1])
            self.assertEqual((ip,rest), ('127.0.0.1',[]))
            with connected, server.accept()[0] as other:
                connected.sendall(b'x')
                self.assertEqual(other.recv(1), b'x')

    def test_connect_timeout_moves_to_next_relay(self):
        tunnel, remote = self.pair()
        client = self.start([TimeoutError(), tunnel])
        client.sendall(request(GATE) + b'abcd')
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(read_n(remote, 4), b'abcd')
        self.finish(client)
        self.assertEqual(self.calls, [(ip,443) for ip in NODES])

    def test_all_fail_closed(self):
        client = self.start([TimeoutError(), ConnectionRefusedError()])
        client.sendall(request(GATE))
        self.assertIn(b'502 Bad Gateway', client.recv(512))
        self.assertEqual(client.recv(1), b'')
        self.finish(client)
        self.assertEqual(self.calls, [(ip,443) for ip in NODES])

    def test_stalled_tls_hello_retries_only_hello(self):
        one, slow = self.pair()
        two, good = self.pair()
        client = self.start([one, two])
        hello = client_hello()
        self.assertTrue(proxy.complete_hello(hello))
        payload = b'private business bytes'
        client.sendall(request(GATE) + hello + payload)
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(read_n(slow, len(hello)), hello)
        self.assertEqual(slow.recv(1), b'')
        self.assertEqual(read_n(good, len(hello)), hello)
        good.sendall(b'server hello')
        self.assertEqual(read_n(client, 12), b'server hello')
        self.assertEqual(read_n(good, len(payload)), payload)
        self.finish(client)
        self.assertEqual(len(self.calls), 2)

    def test_stream_bytes_never_replayed_after_server_data(self):
        one, remote = self.pair()
        client = self.start([one])
        hello = client_hello()
        client.sendall(request(GATE))
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        # Incomplete initial client reads are normal.
        client.sendall(hello[:3])
        client.sendall(hello[3:])
        self.assertEqual(read_n(remote,len(hello)), hello)
        remote.sendall(b'S')
        self.assertEqual(client.recv(1), b'S')
        client.sendall(b'command')
        self.assertEqual(read_n(remote,7), b'command')
        remote.close()
        self.assertEqual(client.recv(1), b'')
        self.finish(client)
        self.assertEqual(self.calls, [(NODES[0],443)])

    def test_opaque_or_fragmented_tls_data_never_replayed(self):
        one, remote = self.pair()
        client = self.start([one])
        opaque = b'\x16\x03\x03\x00\x05\x01\x00\x00\x04x'
        self.assertFalse(proxy.complete_hello(opaque))
        client.sendall(request(GATE) + opaque)
        self.assertEqual(read_n(remote,len(opaque)), opaque)
        remote.close()
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(client.recv(1), b'')
        self.finish(client)
        self.assertEqual(self.calls, [(NODES[0],443)])

    def test_both_tls_nodes_stall_no_second_http_status(self):
        one, slow1 = self.pair()
        two, slow2 = self.pair()
        client = self.start([one,two])
        hello = client_hello()
        client.sendall(request(GATE) + hello + b'secret')
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(client.recv(1), b'')
        for remote in (slow1,slow2):
            self.assertEqual(read_n(remote, len(hello)), hello)
            self.assertEqual(remote.recv(1), b'')
        self.finish(client)
        self.assertEqual(self.calls, [(ip,443) for ip in NODES])

    def test_non_gate_passes_early_data_once(self):
        one, remote = self.pair()
        client = self.start([one])
        client.sendall(request('other.example:1234') + b'first')
        self.assertEqual(read_n(client, len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(read_n(remote,5), b'first')
        self.finish(client)
        self.assertEqual(self.calls, [('other.example',1234)])

    def test_gate_nonstandard_port_rejected(self):
        client = self.start([])
        client.sendall(request('CloudCode-pa.googleapis.com.:80'))
        self.assertIn(b'403', client.recv(200))
        self.finish(client)
        self.assertEqual(self.calls, [])

    def test_split_fatal_alert_is_not_sent_to_client(self):
        one, bad = self.pair()
        two, good = self.pair()
        client = self.start([one, two])
        hello = client_hello()
        client.sendall(request(GATE) + hello + b'payload')
        self.assertEqual(read_n(client,len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(read_n(bad,len(hello)), hello)
        alert = bytes.fromhex('15030300020228')
        bad.sendall(alert[:2])
        bad.sendall(alert[2:])
        self.assertEqual(read_n(good,len(hello)), hello)
        self.assertEqual(bad.recv(1), b'')
        reply = bytes.fromhex('1603030006020000020303')
        good.sendall(reply)
        self.assertEqual(read_n(client,len(reply)),reply)
        self.assertEqual(read_n(good,7), b'payload')
        self.finish(client)
        self.assertEqual(self.pools['daily-cloudcode-pa.googleapis.com'].preferred,NODES[1])
        self.assertIsNone(self.pools['cloudcode-pa.googleapis.com'].preferred)
        self.assertEqual(self.pools['cloudcode-pa.googleapis.com'].cool_until, {})

    def test_nonfatal_alert_forwarded_without_retry(self):
        one, remote = self.pair()
        client = self.start([one])
        hello = client_hello()
        client.sendall(request(GATE) + hello)
        self.assertEqual(read_n(client,len(proxy.ESTABLISHED)), proxy.ESTABLISHED)
        self.assertEqual(read_n(remote,len(hello)), hello)
        warning = bytes.fromhex('15030300020100')
        remote.sendall(warning)
        self.assertEqual(read_n(client,len(warning)),warning)
        self.finish(client)
        self.assertIsNone(self.pools['daily-cloudcode-pa.googleapis.com'].preferred)
        self.assertEqual(len(self.calls),1)

    def test_success_prefers_node_only_within_same_host(self):
        daily = self.pools['daily-cloudcode-pa.googleapis.com']
        cloud = self.pools['cloudcode-pa.googleapis.com']
        cloud.succeeded(NODES[1])
        self.assertEqual(cloud.candidates()[0],NODES[1])
        self.assertEqual(cloud.candidates()[0],NODES[1])
        self.assertEqual(daily.candidates()[0],NODES[0])
        daily.failed(NODES[1], 'connect')
        self.assertEqual(cloud.candidates()[0],NODES[1])
        cloud.failed(NODES[1], 'initial-tls-fatal-alert')
        self.assertEqual(cloud.candidates()[0],NODES[0])

    def test_failure_deprioritizes_node_across_connections(self):
        pool = proxy.RelayPool(NODES)
        self.assertEqual(pool.candidates(), list(NODES))
        pool.failed(NODES[0], 'connect')
        self.assertEqual(pool.candidates()[0], NODES[1])
        self.assertEqual(pool.candidates()[0], NODES[1])


if __name__ == '__main__':
    unittest.main()
