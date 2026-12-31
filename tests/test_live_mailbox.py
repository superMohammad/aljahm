"""The live mailbox, run controls, mid-run message injection and retry-guidance appending."""

import tempfile
import threading
import unittest
from pathlib import Path

from aljahm.cancel import Budget, CancelToken
from aljahm.config import DEFAULT_SPEC, parse_spec
from aljahm.live import Mailbox, RunControls, UserMessage
from aljahm.session import SessionSetup, _deliver, _message_body, _retry_message, new_state
from aljahm.trace import Trace
from aljahm.workspace import Workspace


class MailboxTests(unittest.TestCase):
    def test_delivers_in_order_exactly_once(self) -> None:
        box = Mailbox()
        box.push("first", ())
        box.push("second", ("a.png",))
        drained = box.drain()
        self.assertEqual([m.text for m in drained], ["first", "second"])
        self.assertEqual(drained[1].files, ("a.png",))
        self.assertEqual(box.drain(), ())  # exactly-once: nothing left after draining

    def test_concurrent_push_then_drain_loses_nothing(self) -> None:
        box = Mailbox()
        start = threading.Event()
        collected: list[UserMessage] = []
        stop = threading.Event()

        def drainer() -> None:
            while not stop.is_set() or box.pending:
                collected.extend(box.drain())

        def pusher(base: int) -> None:
            start.wait()
            for i in range(25):
                box.push(f"{base}-{i}", ())

        drain_thread = threading.Thread(target=drainer)
        drain_thread.start()
        pushers = [threading.Thread(target=pusher, args=(base,)) for base in range(4)]
        for thread in pushers:
            thread.start()
        start.set()
        for thread in pushers:
            thread.join()
        stop.set()
        drain_thread.join()
        self.assertEqual(len(collected), 100)
        self.assertEqual(len({m.text for m in collected}), 100)  # no duplicates, no loss


class RunControlsTests(unittest.TestCase):
    def test_read_and_update_are_thread_safe(self) -> None:
        controls = RunControls(max_attempts=3, retry_guidance="")
        self.assertEqual(controls.max_attempts, 3)

        def hammer() -> None:
            for i in range(1, 101):
                controls.set_max_attempts(i)
                controls.set_retry_guidance(f"g{i}")

        threads = [threading.Thread(target=hammer) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(controls.max_attempts, 100)
        self.assertEqual(controls.retry_guidance, "g100")


def _setup(controls: RunControls, trace: Trace, root: Path) -> SessionSetup:
    workspace = Workspace(root=root, commands=(), internet=False)
    spec = parse_spec(dict(DEFAULT_SPEC, steps=["do it"]), {})
    return SessionSetup(
        spec=spec, client=object(), tools={}, prompts={}, result_schema={}, checks=(),
        workspace=workspace, check_workspace=workspace, budget=Budget(None), controls=controls,
        started=0.0, started_monotonic=0.0, trace=trace, cancel=CancelToken(),
        live=lambda _node, _progress: None, label="1",
        save=lambda _state: None, account=lambda *_args: None,
    )


class DeliverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.trace = Trace(self.root / "trace.jsonl")

    def _state(self):
        return new_state("system", "brief", (), ())

    def test_injects_a_user_turn_and_a_trace_node(self) -> None:
        controls = RunControls(max_attempts=3, retry_guidance="")
        controls.mailbox.push("look at the admin panel", ("uploads/creds.txt",))
        setup = _setup(controls, self.trace, self.root)
        before = len(self._state().messages)
        state = _deliver(setup, self._state())
        self.assertEqual(len(state.messages), before + 1)
        injected = state.messages[-1]
        self.assertEqual(injected.role, "user")
        self.assertIn("look at the admin panel", injected.content)
        self.assertIn("uploads/creds.txt", injected.content)
        lines = (self.root / "trace.jsonl").read_text(encoding="utf-8")
        self.assertIn("You sent a message", lines)

    def test_empty_mailbox_is_a_noop(self) -> None:
        controls = RunControls(max_attempts=3, retry_guidance="")
        setup = _setup(controls, self.trace, self.root)
        state = self._state()
        self.assertEqual(_deliver(setup, state).messages, state.messages)

    def test_message_body_names_attached_files(self) -> None:
        self.assertEqual(_message_body(UserMessage("hi", (), 0.0)), "hi")
        body = _message_body(UserMessage("hi", ("a.png", "b.txt"), 0.0))
        self.assertIn("a.png, b.txt", body)
        self.assertEqual(_message_body(UserMessage("", (), 0.0)), "(empty message)")


class RetryGuidanceTests(unittest.TestCase):
    def test_guidance_is_literal_not_substituted(self) -> None:
        # Guidance that happens to contain a placeholder must survive verbatim, never be filled.
        body = _retry_message("problems:\n- x", "focus on IDOR {{problems}} and {{goal}}")
        self.assertIn("{{problems}}", body)
        self.assertIn("{{goal}}", body)
        self.assertTrue(body.startswith("problems:\n- x"))

    def test_empty_guidance_leaves_the_prompt_unchanged(self) -> None:
        self.assertEqual(_retry_message("the prompt", ""), "the prompt")
        self.assertEqual(_retry_message("the prompt", "   "), "the prompt")


if __name__ == "__main__":
    unittest.main()
