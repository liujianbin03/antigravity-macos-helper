"""Deterministic relay health tests with no external connections."""

import ssl
import unittest
from unittest.mock import Mock, patch

import sni_proxy as proxy


PRIMARY, BACKUP = "192.0.2.1", "192.0.2.2"


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        clock = patch.object(proxy.time, "monotonic", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.pool = proxy.RelayPool([PRIMARY, BACKUP], "example.invalid")
        self.pool.latency = {PRIMARY: 1, BACKUP: 1.5}
        self.pool.verified[BACKUP] = self.now

    def simulate(self, queue, rate, retransmit):
        sock = Mock()
        done = Mock()
        done.is_set.return_value = False

        def tick(seconds):
            self.now += seconds
            return self.now > 1030

        done.wait.side_effect = tick
        samples = [(queue, 330, i * rate, i * retransmit) for i in range(0, 35, 5)]
        with patch.object(proxy.sys, "platform", "darwin"), \
                patch.object(proxy, "tcp_stats", side_effect=samples):
            proxy.watch_upload(sock, self.pool, PRIMARY, done)
        return sock.shutdown.called

    def test_stall_and_recovery(self):
        self.assertTrue(self.simulate(130000, 4500, 1200))
        self.assertEqual(self.pool.candidates(), [BACKUP])
        self.now += 601
        self.assertEqual(self.pool.candidates()[0], PRIMARY)

    def test_no_recent_backup_keeps_stream(self):
        self.pool.verified.clear()
        self.assertFalse(self.simulate(130000, 4500, 1200))
        self.assertEqual(self.pool.candidates(), [BACKUP])

    def test_waiting_for_model_is_not_congestion(self):
        self.assertFalse(self.simulate(0, 0, 0))
        self.assertEqual(self.pool.candidates()[0], PRIMARY)

    def test_retransmission_demotes_without_closing_fast_stream(self):
        self.assertFalse(self.simulate(130000, 100000, 30000))
        self.assertEqual(self.pool.candidates(), [BACKUP])

    def test_certificate_failure_survives_cooldown_until_verified(self):
        with patch.object(proxy.socket, "create_connection",
                          side_effect=ssl.SSLCertVerificationError()):
            self.pool.probe(PRIMARY)
        self.now += 601
        self.assertEqual(self.pool.candidates(), [BACKUP])
        with patch.object(proxy.socket, "create_connection"), patch.object(proxy, "TLS"):
            self.pool.probe(PRIMARY)
        self.assertIn(PRIMARY, self.pool.candidates())

    def test_no_dial_when_all_relays_cooling(self):
        for ip in self.pool.addresses:
            self.pool.failed(ip, "test")
        with patch.object(proxy, "start_connect") as dial:
            self.assertEqual(list(proxy.gate_connections(self.pool, self.now + 2)), [])
            dial.assert_not_called()
