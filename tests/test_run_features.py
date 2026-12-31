"""Run-level wiring for the new features: provider secrets, the provider-check endpoint and the report endpoint."""

import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

from test_providers import FakeProvider

from aljahm import provenance
from aljahm.web.runs import ACTIVE, MAX_UPLOAD_BYTES, RunManager
from aljahm.web.server import Server, build_handler

PROJECT = Path(__file__).resolve().parents[1]
DEAD = "http://127.0.0.1:1/v1"  # nothing listens here; the background worker fails fast and leaves the files intact


class RunFeatures(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.project = self.folder / "project"
        for name in ("agents", "checks", "plugins", "prompts", "skills"):
            shutil.copytree(PROJECT / name, self.project / name)
        data = self.folder / "data"
        data.mkdir()
        self.manager = RunManager(self.project, data)
        self.server = Server(("127.0.0.1", 0), build_handler(self.manager, self.project))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.manager._lock_file.close)

    def api(self, method: str, path: str, body: object = None) -> tuple[int, object]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body).encode() if body is not None else None
        connection.request(method, path, payload, {"Content-Type": "application/json"})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def raw(self, method: str, path: str, body: bytes, content_type: str) -> tuple[int, object]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        connection.request(method, path, body, {"Content-Type": content_type})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, data

    def create(self, **spec: object) -> dict:
        base = {"agent": "pentest", "steps": ["test it"], "base_url": DEAD}
        status, data = self.api("POST", "/api/runs", {**base, **spec})
        self.assertEqual(status, 201, data)
        return json.loads(data)

    def settle(self, run_id: str) -> str:
        """Wait until the background worker has moved the run out of the active set (it fails fast against DEAD)."""
        for _ in range(200):
            if self.manager.get(run_id).status not in ACTIVE:
                return self.manager.get(run_id).status
            time.sleep(0.05)
        self.fail("run never settled")

    # ---- uploads ----

    def test_upload_lands_in_work_uploads(self) -> None:
        run = self.create()
        status, data = self.raw("POST", f"/api/runs/{run['id']}/upload?name=notes.txt", b"hello", "text/plain")
        self.assertEqual(status, 201, data)
        path = json.loads(data)["path"]
        self.assertEqual(path, "/work/uploads/notes.txt")
        self.assertEqual((Path(run["folder"]) / "uploads" / "notes.txt").read_bytes(), b"hello")

    def test_upload_rejects_traversal_and_bad_names(self) -> None:
        run = self.create()
        work_parent = Path(run["folder"]).parent
        for name in ("../../etc/passwd", "/etc/passwd", "..\\..\\x", "a/../../b", "x\x00y", "e" * 300, "..", "."):
            encoded = urllib.parse.quote(name, safe="")
            status, _ = self.raw("POST", f"/api/runs/{run['id']}/upload?name={encoded}", b"x", "application/octet-stream")
            self.assertEqual(status, 400, name)
        # Nothing escaped the workspace.
        self.assertFalse((work_parent.parent / "passwd").exists())
        self.assertEqual(list((Path(run["folder"]) / "uploads").glob("*")) if (Path(run["folder"]) / "uploads").exists() else [], [])

    def test_upload_oversize_is_rejected_with_no_partial_file(self) -> None:
        run = self.create()
        # Declare an over-limit Content-Length but send only a byte: the server must reject on the header alone.
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        connection.putrequest("POST", f"/api/runs/{run['id']}/upload?name=big.bin")
        connection.putheader("Content-Type", "application/octet-stream")
        connection.putheader("Content-Length", str(MAX_UPLOAD_BYTES + 1))
        connection.endheaders()
        connection.send(b"x")
        status = connection.getresponse().status
        connection.close()
        self.assertEqual(status, 400)
        uploads = Path(run["folder"]) / "uploads"
        self.assertFalse(uploads.exists() and any(uploads.iterdir()))

    def test_upload_collision_keeps_both(self) -> None:
        run = self.create()
        self.raw("POST", f"/api/runs/{run['id']}/upload?name=p.txt", b"one", "text/plain")
        status, data = self.raw("POST", f"/api/runs/{run['id']}/upload?name=p.txt", b"two", "text/plain")
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(data)["path"], "/work/uploads/p-1.txt")

    def test_upload_to_unknown_run_is_404(self) -> None:
        status, _ = self.raw("POST", "/api/runs/nope/upload?name=x.txt", b"x", "text/plain")
        self.assertEqual(status, 404)

    def test_json_routes_still_reject_non_json(self) -> None:
        run = self.create()
        status, _ = self.raw("POST", f"/api/runs/{run['id']}/message", b"text=hi", "text/plain")
        self.assertEqual(status, 400)

    # ---- live PATCH: attempts, retry guidance ----

    def test_patch_rejects_bad_attempts_and_unknown_fields(self) -> None:
        run = self.create()
        rid = run["id"]
        for value in (0, 101, 1.5, True, "3"):
            status, _ = self.api("PATCH", f"/api/runs/{rid}", {"max_attempts": value})
            self.assertEqual(status, 400, value)
        status, _ = self.api("PATCH", f"/api/runs/{rid}", {"nonsense": 1})
        self.assertEqual(status, 400)
        status, _ = self.api("PATCH", f"/api/runs/{rid}", {})
        self.assertEqual(status, 400)

    def test_patch_on_settled_run_conflicts(self) -> None:
        run = self.create()
        self.settle(run["id"])
        status, _ = self.api("PATCH", f"/api/runs/{run['id']}", {"max_attempts": 5})
        self.assertEqual(status, 409)

    # ---- messages ----

    def test_empty_message_is_rejected(self) -> None:
        run = self.create()
        status, _ = self.api("POST", f"/api/runs/{run['id']}/message", {"text": "", "files": []})
        self.assertEqual(status, 400)

    def test_message_to_settled_run_routes_to_resume(self) -> None:
        run = self.create()
        self.settle(run["id"])
        status, data = self.api("POST", f"/api/runs/{run['id']}/message", {"text": "keep going"})
        self.assertEqual(status, 200, data)
        self.assertIn(json.loads(data)["status"], ("queued", "running"))

    # ---- done-resume + guards ----

    def test_resume_guard_blocks_concurrent_resume(self) -> None:
        run = self.create()
        self.settle(run["id"])
        self.manager._resuming.add(run["id"])
        status, _ = self.api("POST", f"/api/runs/{run['id']}/resume", {"answer": ""})
        self.assertEqual(status, 409)
        self.manager._resuming.discard(run["id"])

    # ---- backward compatibility ----

    def test_old_run_json_without_new_fields_still_loads(self) -> None:
        run = self.create()
        self.settle(run["id"])
        run_json = Path(run["folder"]).parent / "run.json"
        stored = json.loads(run_json.read_text())
        for field in ("top_p", "retry_guidance"):
            stored["spec"].pop(field, None)
        run_json.write_text(json.dumps(stored))
        # A fresh manager loads older specs (defaults merged) without raising. Release the lock first.
        self.manager._lock_file.close()
        reloaded = RunManager(self.project, self.folder / "data")
        self.addCleanup(reloaded._lock_file.close)
        self.assertIn(run["id"], {other.id for other in reloaded.all()})

    # ---- provider secrets ----

    def test_openai_key_is_kept_out_of_spec_run_and_provenance(self) -> None:
        run = self.create(provider="openai", model="gpt-x", api_key="sk-TOP-SECRET")
        self.assertEqual(run["spec"]["provider"], "openai")
        self.assertNotIn("api_key", run["spec"])
        run_folder = Path(run["folder"]).parent
        self.assertNotIn("sk-TOP-SECRET", (run_folder / "run.json").read_text())
        manifest = provenance.read(run_folder)
        self.assertNotIn("sk-TOP-SECRET", json.dumps(manifest))
        secret = json.loads((run_folder / "secret.json").read_text())
        self.assertEqual(secret["api_key"], "sk-TOP-SECRET")

    def test_profile_key_never_leaves_the_server(self) -> None:
        status, _ = self.api("POST", "/api/providers", {
            "name": "openrouter", "provider": "openai", "base_url": "https://api.example/v1",
            "model": "gpt-x", "api_key": "sk-PROFILE-SECRET",
        })
        self.assertEqual(status, 200)
        status, listed = self.api("GET", "/api/providers")
        self.assertEqual(status, 200)
        self.assertNotIn("sk-PROFILE-SECRET", listed.decode())
        # Create without an explicit base_url, so the profile supplies it server-side.
        status, data = self.api("POST", "/api/runs",
                               {"agent": "pentest", "steps": ["test it"], "provider": "openai",
                                "model": "gpt-x", "provider_profile": "openrouter"})
        self.assertEqual(status, 201, data)
        run = json.loads(data)
        run_folder = Path(run["folder"]).parent
        self.assertNotIn("sk-PROFILE-SECRET", (run_folder / "run.json").read_text())
        self.assertNotIn("sk-PROFILE-SECRET", json.dumps(provenance.read(run_folder)))
        self.assertNotIn("sk-PROFILE-SECRET", run["spec"].get("base_url", "") + json.dumps(run["spec"]))
        secret = json.loads((run_folder / "secret.json").read_text())
        self.assertEqual(secret["api_key"], "sk-PROFILE-SECRET")
        # The profile filled in the base URL server-side.
        self.assertEqual(run["spec"]["base_url"], "https://api.example/v1")

    def test_unknown_profile_is_rejected(self) -> None:
        status, _ = self.api("POST", "/api/runs",
                             {"agent": "pentest", "steps": ["x"], "provider": "openai", "provider_profile": "ghost"})
        self.assertEqual(status, 409)

    def test_ollama_run_writes_no_secret_file(self) -> None:
        run = self.create(provider="ollama", model="m", base_url="http://127.0.0.1:1")
        self.assertFalse((Path(run["folder"]).parent / "secret.json").exists())

    def test_finding_sweeps_passes_through_to_the_spec(self) -> None:
        run = self.create(finding_sweeps=4)
        self.assertEqual(run["spec"]["finding_sweeps"], 4)

    # ---- provider-check endpoint ----

    def test_provider_check_reports_openai_health(self) -> None:
        fake = FakeProvider(lambda body: [], ["gpt-x", "gpt-y"])
        self.addCleanup(fake.close)
        status, data = self.api("POST", "/api/provider-check",
                                {"provider": "openai", "base_url": fake.url, "model": "gpt-x", "api_key": "k"})
        self.assertEqual(status, 200, data)
        body = json.loads(data)
        self.assertTrue(body["health"]["reachable"])
        self.assertEqual(body["health"]["problems"], [])

    def test_provider_check_rejects_non_object(self) -> None:
        status, _ = self.api("POST", "/api/provider-check", [1, 2, 3])
        self.assertEqual(status, 400)

    # ---- report endpoint ----

    def test_report_endpoint_returns_pdf(self) -> None:
        run = self.create()
        work = Path(run["folder"])
        work.mkdir(parents=True, exist_ok=True)
        report = {
            "target": "http://localhost:3000",
            "summary": {"en": "One flaw was found.", "ar": "اكتُشف خلل واحد."},
            "findings": [{
                "id": "F1", "title": {"en": "SQLi", "ar": "حقن SQL"}, "severity": "critical", "wstg": "WSTG-INPV-05",
                "description": {"en": "Injectable `q`.", "ar": "المعامل `q` قابل للحقن."},
                "impact": {"en": "DB read.", "ar": "قراءة قاعدة البيانات."},
                "steps": {"en": "Send a payload.", "ar": "أرسل حمولة."},
                "remediation": {"en": "Parameterize.", "ar": "استخدم استعلامات مُعاملة."},
            }],
        }
        (work / "report.json").write_text(json.dumps(report), encoding="utf-8")
        for lang in ("en", "ar"):
            status, data = self.api("GET", f"/api/runs/{run['id']}/report?lang={lang}")
            self.assertEqual(status, 200, lang)
            self.assertTrue(data.startswith(b"%PDF-"), lang)

    def test_report_endpoint_rejects_bad_language(self) -> None:
        run = self.create()
        status, _ = self.api("GET", f"/api/runs/{run['id']}/report?lang=fr")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
