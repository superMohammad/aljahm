"""Server-side provider profiles: reuse a key across runs while never exposing it over the API or on disk in run data."""

import json
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from aljahm.web.providers_store import ProfileError, ProviderStore


class ProviderStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = Path(tempfile.mkdtemp()) / "providers.json"
        self.store = ProviderStore(self.path)

    def test_list_omits_the_key(self) -> None:
        self.store.save({"name": "openrouter", "provider": "openai", "base_url": "https://x/v1",
                         "model": "m", "api_key": "sk-SECRET"})
        listed = self.store.list()
        self.assertEqual(listed[0]["name"], "openrouter")
        self.assertNotIn("api_key", listed[0])
        self.assertNotIn("sk-SECRET", json.dumps(listed))

    def test_key_reads_back_only_through_key(self) -> None:
        self.store.save({"name": "p", "provider": "openai", "base_url": "https://x/v1", "api_key": "sk-K"})
        self.assertEqual(self.store.key("p"), "sk-K")
        self.assertIsNone(self.store.key("missing"))

    def test_file_is_0600(self) -> None:
        self.store.save({"name": "p", "provider": "openai", "base_url": "https://x/v1", "api_key": "sk-K"})
        mode = stat.S_IMODE(self.path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_corrupt_file_raises_not_silent_empty(self) -> None:
        self.path.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ProfileError):
            self.store.list()

    def test_save_validates(self) -> None:
        with self.assertRaises(ProfileError):
            self.store.save({"name": "", "provider": "openai", "base_url": "https://x"})
        with self.assertRaises(ProfileError):
            self.store.save({"name": "p", "provider": "weird", "base_url": "https://x"})
        with self.assertRaises(ProfileError):
            self.store.save({"name": "p", "provider": "openai", "base_url": ""})

    def test_delete(self) -> None:
        self.store.save({"name": "p", "provider": "openai", "base_url": "https://x/v1", "api_key": "k"})
        self.store.delete("p")
        self.assertEqual(self.store.list(), [])
        self.store.delete("p")  # deleting a missing profile is a no-op, not an error

    def test_concurrent_saves_keep_valid_json(self) -> None:
        def save(index: int) -> None:
            self.store.save({"name": f"p{index}", "provider": "openai", "base_url": "https://x/v1", "api_key": f"k{index}"})

        threads = [threading.Thread(target=save, args=(i,)) for i in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        json.loads(self.path.read_text(encoding="utf-8"))  # always parseable
        self.assertEqual(len(self.store.list()), 20)


if __name__ == "__main__":
    unittest.main()
