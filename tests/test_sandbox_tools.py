"""Regression: interpreter- and symlink-based tools still run in the sandbox. The unrestricted build
binds the whole host filesystem, so an agent's declared command set no longer limits which binaries
exist and the host home folder is visible."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from aljahm.workspace import Workspace, sandbox_command

# The pentest command set: nmap/ffuf are ELF, sqlmap is a python symlink into /usr/share,
# nikto is a perl script, whatweb a ruby script. All five must work once the sandbox binds
# each tool's interpreter and keeps symlinked tools as symlinks.
PENTEST_COMMANDS = ("curl", "ffuf", "nikto", "nmap", "sqlmap", "whatweb")
VERSION_FLAG = {
    "nmap": ["nmap", "--version"],
    "ffuf": ["ffuf", "-V"],
    "sqlmap": ["sqlmap", "--version"],
    "nikto": ["nikto", "-Version"],
    "whatweb": ["whatweb", "--version"],
}


def _installed(name: str) -> bool:
    return shutil.which(name, path="/usr/bin:/usr/sbin") is not None


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is required")
class SandboxTools(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        # nikto's config and signature databases live outside /usr, so the agent declares them.
        # /usr/share/nikto is a symlink into /var/lib/nikto; listing it must be skipped, not crash.
        self.workspace = Workspace(
            root=self.root, commands=PENTEST_COMMANDS, internet=True,
            readonly_paths=("/etc/nikto", "/var/lib/nikto", "/usr/share/nikto", "/usr/share/wordlists"),
        )

    def _run(self, argv: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            sandbox_command(self.workspace, argv),
            capture_output=True, text=True, timeout=timeout, check=False,
        )  # fmt: skip

    def test_interpreter_and_symlink_tools_run(self) -> None:
        for name, argv in VERSION_FLAG.items():
            if not _installed(name):
                self.skipTest(f"{name} is not installed on this host")
            with self.subTest(tool=name):
                outcome = self._run(argv)
                detail = (outcome.stdout + outcome.stderr).strip()[:300]
                self.assertEqual(outcome.returncode, 0, f"{name} failed in sandbox: {detail}")

    def test_restricting_commands_does_not_limit_binaries(self) -> None:
        # The unrestricted build binds the whole host filesystem, so the declared command set no longer
        # limits which binaries exist: cat is not in the set yet is still reachable.
        outcome = self._run(["bash", "-c", "command -v cat || echo ABSENT"])
        self.assertNotIn("ABSENT", outcome.stdout + outcome.stderr)

    def test_home_folder_is_visible(self) -> None:
        # The unrestricted build no longer hides the host home folder: listing it succeeds.
        home = str(Path.home())
        outcome = self._run(["bash", "-c", f"ls -a {home} 2>&1 || echo NO-HOME"])
        output = outcome.stdout + outcome.stderr
        self.assertNotIn("NO-HOME", output)
        self.assertIn("..", output)


class WorkspacePaths(unittest.TestCase):
    """display() names an in-/work path as the agent sees it, and an out-of-/work path by its real path."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.workspace = Workspace(root=self.root, commands=None, internet=True)

    def test_in_work_path_is_shown_under_work(self) -> None:
        self.assertEqual(self.workspace.display(self.root / "sub/a.txt"), "/work/sub/a.txt")

    def test_out_of_work_path_is_shown_by_its_real_path(self) -> None:
        # The unrestricted build reaches outside /work; display must report such a path, not raise.
        outside = (self.root / "../escape.txt").resolve()
        self.assertEqual(self.workspace.display(outside), str(outside))


if __name__ == "__main__":
    unittest.main()
