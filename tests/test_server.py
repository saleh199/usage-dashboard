import contextlib
import http.client
import io
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ["USAGE_SAVER_PRICING"] = os.devnull  # never read a refreshed price file
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugin" / "dashboard"))

import server  # noqa: E402
from collectors.transcript_index import TranscriptIndex  # noqa: E402


class HostHeaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(server, "INDEX", TranscriptIndex(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        self.addCleanup(self.httpd.server_close)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.shutdown)

    def status(self, host, method="GET", path="/api/health"):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        self.addCleanup(c.close)
        c.putrequest(method, path, skip_host=True)
        if host is not None:
            c.putheader("Host", host)
        c.endheaders()
        return c.getresponse().status

    def test_local_names_are_served(self):
        for host in ("127.0.0.1:8765", "localhost:9000", "LOCALHOST", "[::1]:8765"):
            self.assertEqual(self.status(host), 200, host)

    def test_other_names_are_refused(self):
        for host in ("evil.example", "evil.example:8765", "127.0.0.1.evil.example", "[bad", "", None):
            for path in ("/api/all", "/"):
                self.assertEqual(self.status(host, path=path), 403, (host, path))
        self.assertEqual(self.status("evil.example", "POST", "/api/pricing/refresh"), 403)

    def test_remote_access_adds_addresses_and_this_machines_name_only(self):
        with mock.patch.object(server, "ALLOW_REMOTE", True), \
                mock.patch.object(server.socket, "gethostname", return_value="My-Laptop.lan"):
            for host in ("192.168.1.5:8765", "[fd00::1]:8765", "my-laptop.lan", "my-laptop", "my-laptop.local:8765"):
                self.assertEqual(self.status(host), 200, host)
            for host in ("evil.example", "", None):
                self.assertEqual(self.status(host), 403, host)


class BindTests(unittest.TestCase):
    def test_starting_looks_up_no_hostname(self):
        with mock.patch.object(server.socket, "getfqdn", side_effect=AssertionError("reverse DNS lookup")):
            httpd = server.Server(("127.0.0.1", 0), server.Handler)
        self.addCleanup(httpd.server_close)
        self.assertEqual(httpd.server_port, httpd.server_address[1])

    def test_a_network_address_needs_the_flag(self):
        for host in ("0.0.0.0", "192.168.1.5", "", "my-laptop.lan"):
            with mock.patch.object(sys, "argv", ["server.py", "--host", host]), \
                    contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                server.main()
            self.assertIn("--allow-remote", err.getvalue(), host)

    def test_loopback_addresses_need_no_flag(self):
        for host in ("127.0.0.1", "127.0.0.2", "localhost"):
            self.assertTrue(server.is_loopback(host), host)


if __name__ == "__main__":
    unittest.main()
