"""The console's chat history names each conversation by its first message."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ts_harness.agent.sessions import SessionStore, reset_session_store
from ts_harness.agent.transcript import TranscriptStore, reset_transcript_store
from ts_harness.gateway import admin_bff
from ts_harness.gateway.auth import AuthContext


class FirstUserMessagesTests(unittest.TestCase):
    def test_jsonl_returns_the_earliest_user_message_per_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TranscriptStore(path=Path(tmp) / "t.jsonl")
            store.append_messages(
                "s1",
                [
                    {"role": "assistant", "content": "Hello, how can I help?"},
                    {"role": "user", "content": "  "},
                    {"role": "user", "content": "What is blocked on PROJ-12?"},
                    {"role": "assistant", "content": "Nothing right now."},
                ],
            )
            store.append_messages("s1", [{"role": "user", "content": "And PROJ-14?"}])
            store.append_messages("s2", [{"role": "assistant", "content": "only a reply"}])
            store.append_messages("s3", [{"role": "user", "content": "Summarize delivery"}])

            found = store.first_user_messages(["s1", "s2", "s3", "missing", ""])

        self.assertEqual(found, {"s1": "What is blocked on PROJ-12?", "s3": "Summarize delivery"})

    def test_empty_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = TranscriptStore(path=Path(tmp) / "none.jsonl")
            self.assertEqual(store.first_user_messages(["s1"]), {})
            self.assertEqual(store.first_user_messages([]), {})


class SessionListTitleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sessions = SessionStore(path=Path(tmp.name) / "sessions.json")
        reset_session_store(self.sessions)
        self.addCleanup(reset_session_store)
        self.transcripts = TranscriptStore(path=Path(tmp.name) / "transcripts.jsonl")
        reset_transcript_store(self.transcripts)
        self.addCleanup(reset_transcript_store)
        self.auth = AuthContext(tenant_id="tenant-a", actor_id="admin:U1")
        patcher = mock.patch.object(admin_bff, "_memory_client", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _session(self, thread: str):
        return self.sessions.get_or_create(
            tenant_id="tenant-a",
            source="web",
            agent_id="orchestrator",
            thread_id=thread,
        )

    def test_each_session_carries_its_first_message(self):
        first = self._session("web:a")
        second = self._session("web:b")
        long_text = "Plan the release for org/web " + "and more detail " * 20
        self.transcripts.append_messages(
            first.session_id,
            [{"role": "user", "content": "Show blocked\n  work"}, {"role": "assistant", "content": "ok"}],
        )
        self.transcripts.append_messages(second.session_id, [{"role": "user", "content": long_text}])

        out = admin_bff.list_sessions_admin(None, self.auth, channel="web")

        by_id = {row["session_id"]: row for row in out["sessions"]}
        self.assertEqual(by_id[first.session_id]["first_message"], "Show blocked work")
        title = by_id[second.session_id]["first_message"]
        self.assertTrue(title.startswith("Plan the release for org/web"))
        self.assertLessEqual(len(title), admin_bff.SESSION_TITLE_CHARS)
        self.assertTrue(title.endswith("…"))

    def test_session_without_messages_has_an_empty_title(self):
        session = self._session("web:c")
        out = admin_bff.list_sessions_admin(None, self.auth, channel="web")
        self.assertEqual(out["sessions"][0]["session_id"], session.session_id)
        self.assertEqual(out["sessions"][0]["first_message"], "")

    def test_transcript_failure_still_lists_sessions(self):
        session = self._session("web:d")
        with mock.patch.object(TranscriptStore, "first_user_messages", side_effect=RuntimeError("db down")):
            out = admin_bff.list_sessions_admin(None, self.auth, channel="web")
        self.assertEqual([row["session_id"] for row in out["sessions"]], [session.session_id])
        self.assertEqual(out["sessions"][0]["first_message"], "")


if __name__ == "__main__":
    unittest.main()
