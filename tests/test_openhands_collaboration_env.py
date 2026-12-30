"""Environment contract for enabling OpenHands collaboration."""
from genesis_protocol.background import runner


def test_collaboration_worker_accepts_flag_value_two(monkeypatch):
    from genesis_protocol.integrations import openhands_conversation

    monkeypatch.setenv("GLUTEN_OPENHANDS_COLLABORATION", "2")
    monkeypatch.setenv("OPENHANDS_API_KEY", "test-cloud-key")

    class FakeWorker:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(
        openhands_conversation, "OpenHandsCollaborationWorker", FakeWorker
    )

    worker = runner._build_collaboration_worker()

    assert isinstance(worker, FakeWorker)
    assert worker.kwargs == {"max_sessions": 2, "max_events_per_session": 1}


def test_collaboration_worker_stays_off_without_api_key(monkeypatch):
    monkeypatch.setenv("GLUTEN_OPENHANDS_COLLABORATION", "2")
    monkeypatch.delenv("OPENHANDS_API_KEY", raising=False)

    assert runner._build_collaboration_worker() is None
