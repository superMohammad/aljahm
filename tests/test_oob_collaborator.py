"""The oob_collaborator plugin: a live loopback listener records hits, and job-scoped cleanup shuts the
listeners down when the job ends so their sockets and threads do not leak across the server process."""

import os
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from aljahm import resources
from aljahm.cancel import CancelToken
from aljahm.catalog import ToolContext, load_catalog
from aljahm.workspace import Workspace

PROJECT = Path(__file__).resolve().parents[1]


class OobCleanupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.key = str(self.root.resolve())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools
        self.plugin = sys.modules["aljahm_plugin_oob_collaborator"]

    def tearDown(self) -> None:
        resources.close(self.key)
        shutil.rmtree(self.root, ignore_errors=True)

    def _register(self) -> tuple[str, int]:
        before = set(self.plugin._STATE)
        self.tools["oob_register"].run({}, self.context)
        token = (set(self.plugin._STATE) - before).pop()
        return token, self.plugin._STATE[token].http_port

    def test_listener_records_a_hit_then_job_end_shuts_it_down(self) -> None:
        token, port = self._register()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/{token}", timeout=2) as response:
            self.assertEqual(response.status, 200)
        self.assertIn("http", self.tools["oob_poll"].run({"token": token}, self.context))

        resources.close(self.key)  # the run worker does this in its finally when the job ends

        self.assertNotIn(token, self.plugin._STATE)
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1).close()


class OobCallbackHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.key = str(self.root.resolve())
        self.context = ToolContext(Workspace(self.root, None, True), CancelToken(), 100_000)
        self.tools = load_catalog(PROJECT).tools
        self.plugin = sys.modules["aljahm_plugin_oob_collaborator"]

    def tearDown(self) -> None:
        resources.close(self.key)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_outbound_ip_is_valid_ipv4(self) -> None:
        socket.inet_aton(self.plugin.outbound_ip())  # raises on a malformed address

    def test_override_env_is_honored(self) -> None:
        with mock.patch.dict(os.environ, {self.plugin.CALLBACK_HOST_ENV: "203.0.113.7"}):
            self.assertEqual(self.plugin.callback_host(), "203.0.113.7")

    def test_auto_detects_a_valid_ipv4_without_override(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(self.plugin.CALLBACK_HOST_ENV, None)
            socket.inet_aton(self.plugin.callback_host())

    def test_falls_back_to_loopback_and_logs_when_detection_fails(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(self.plugin.CALLBACK_HOST_ENV, None)
            with (
                mock.patch.object(self.plugin, "outbound_ip", side_effect=OSError("no route")),
                self.assertLogs(self.plugin.log, level="WARNING"),
            ):
                host = self.plugin.callback_host()
        self.assertEqual(host, "127.0.0.1")

    def test_register_advertises_chosen_host_not_bind_host(self) -> None:
        with mock.patch.dict(os.environ, {self.plugin.CALLBACK_HOST_ENV: "198.51.100.9"}):
            output = self.tools["oob_register"].run({}, self.context)
        self.assertIn("http://198.51.100.9:", output)
        self.assertNotIn("0.0.0.0", output)


if __name__ == "__main__":
    unittest.main()
