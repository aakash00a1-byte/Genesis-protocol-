"""The production verifier's log reader, tested without the network.

The Hugging Face ``/logs/run`` endpoint is a live ``text/event-stream`` that
does not send EOF while the Space runs. An unbounded ``read()`` blocked until
the socket timeout and raised, so ``space.logs`` always reported
``unverified`` and the log body was never actually inspected. These tests pin
the replacement: a bounded read that terminates on a terminal event, EOF, the
byte cap, the time budget or a transport failure, and that never calls a
truncated read a pass.
"""
from __future__ import annotations

import http.client
import io
import sys
import urllib.error
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_production as vp  # noqa: E402


class FakeResponse:
    """A minimal stand-in for the object ``urlopen`` returns.

    ``read(n)`` yields the queued chunks in order, then ``b""`` (EOF). When
    ``error`` is set, it is raised once ``error_after`` chunks have been read,
    which is how a socket timeout or a dropped connection shows up mid-stream.
    """

    def __init__(self, chunks, *, status=200, error=None, error_after=None):
        self._chunks = list(chunks)
        self.status = status
        self._error = error
        self._error_after = error_after
        self._i = 0

    def read(self, n=-1):
        if self._error is not None and self._i >= self._error_after:
            raise self._error
        if self._i >= len(self._chunks):
            return b""
        chunk = self._chunks[self._i]
        self._i += 1
        return chunk[:n] if n is not None and n >= 0 else chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve(monkeypatch, response):
    monkeypatch.setattr(vp.urllib.request, "urlopen",
                        lambda request, timeout=None: response)


def _serve_error(monkeypatch, exc):
    def _raise(request, timeout=None):
        raise exc
    monkeypatch.setattr(vp.urllib.request, "urlopen", _raise)


# --------------------------------------------------------------- read shape


def test_a_clean_complete_stream_passes(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"boot ok\n", b"ready\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.complete is True
    assert read.reason == "end of stream"
    assert read.status == 200
    assert "ready" in read.body


def test_timeout_midstream_keeps_status_and_is_truncated(monkeypatch):
    _serve(monkeypatch, FakeResponse(
        [b"line1\n", b"line2\n"], error=TimeoutError("read timed out"), error_after=2))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.status == 200            # connected; the timeout came mid-body
    assert read.complete is False
    assert read.reason == "TimeoutError"
    assert "line1" in read.body and "line2" in read.body


def test_time_budget_terminates_before_reading(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"never reached\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs", max_seconds=0.0)

    assert read.complete is False
    assert read.reason == "time budget reached"
    assert read.bytes_read == 0


def test_byte_cap_bounds_the_read(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"aaaa"] * 10))

    read = vp.read_sse_stream("https://example.invalid/logs", max_bytes=8)

    assert read.bytes_read == 8
    assert read.complete is False
    assert read.reason == "byte cap reached"


def test_terminal_event_stops_reading_immediately(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"hello\n", b"event: end\n", b"MUST NOT BE READ\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.complete is True
    assert read.reason == "terminal event"
    assert "MUST NOT BE READ" not in read.body


def test_malformed_events_do_not_crash(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"garbage line\n", b"event:\n", b":comment\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.complete is True
    assert "garbage line" in read.body


def test_incomplete_read_is_truncated(monkeypatch):
    _serve(monkeypatch, FakeResponse(
        [b"partial\n"], error=http.client.IncompleteRead(b"partial"), error_after=1))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.complete is False
    assert read.status == 200


class StreamingResponse(FakeResponse):
    """Like a real HTTPResponse: ``read1`` streams, ``read`` must never be used."""

    def __init__(self, chunks, **kwargs):
        super().__init__(chunks, **kwargs)
        self.read1_calls = 0

    def read1(self, n=-1):
        self.read1_calls += 1
        return super().read(n)

    def read(self, n=-1):
        raise AssertionError("read() must not be used on a streaming response")


def test_a_streaming_response_uses_read1(monkeypatch):
    response = StreamingResponse([b"hello\n", b"world\n"])
    _serve(monkeypatch, response)

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.complete is True
    assert response.read1_calls >= 2
    assert "world" in read.body


def test_read1_timeout_keeps_the_partial_prefix(monkeypatch):
    response = StreamingResponse(
        [b"first\n"], error=TimeoutError("slow stream"), error_after=1)
    _serve(monkeypatch, response)

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.status == 200
    assert read.complete is False
    assert "first" in read.body


def test_chunk_boundary_does_not_duplicate_bytes(monkeypatch):
    _serve(monkeypatch, StreamingResponse([b"abc\ndef", b"ghi\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert read.body == "abc\ndefghi\n"


def test_multibyte_character_split_across_chunks_is_reconstructed(monkeypatch):
    _serve(monkeypatch, StreamingResponse([b"a\xc3", b"\xa9b\n"]))

    read = vp.read_sse_stream("https://example.invalid/logs")

    assert "a\u00e9b" in read.body
    assert "\ufffd" not in read.body


def test_a_secret_split_across_chunks_is_still_detected(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"key hf_", b"B" * 24 + b"\n"]))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.FAIL
    assert "hf_" + "B" * 24 not in checks[0].detail


# ------------------------------------------------------------- check_logs


def test_a_truncated_clean_read_is_unverified_not_pass(monkeypatch):
    _serve(monkeypatch, FakeResponse(
        [b"all good\n"], error=ConnectionResetError("reset"), error_after=1))

    checks = vp.check_logs("token")

    assert checks[0].name == "space.logs"
    assert checks[0].status == vp.UNVERIFIED
    assert checks[0].status != vp.PASS
    assert checks[0].evidence["complete"] is False


def test_a_complete_clean_read_passes(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"all good\n"]))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.PASS


def test_a_complete_but_empty_stream_is_unverified(monkeypatch):
    _serve(monkeypatch, FakeResponse([]))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.UNVERIFIED
    assert checks[0].status != vp.PASS
    assert "no data" in checks[0].detail


def test_error_lines_prevent_pass(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"2026-11-30 ERROR something failed\n"]))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.UNVERIFIED
    assert checks[0].status != vp.PASS
    assert "ERROR" in checks[0].detail


def test_unverified_and_pass_are_distinct_for_the_same_content(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"all good\n"]))
    complete = vp.check_logs("token")[0]

    _serve(monkeypatch, FakeResponse(
        [b"all good\n"], error=TimeoutError("timeout"), error_after=1))
    truncated = vp.check_logs("token")[0]

    assert complete.status == vp.PASS
    assert truncated.status == vp.UNVERIFIED
    assert complete.status != truncated.status


def test_a_traceback_in_a_truncated_prefix_fails(monkeypatch):
    _serve(monkeypatch, FakeResponse(
        [b"Traceback (most recent call last):\n"],
        error=TimeoutError("timeout"), error_after=1))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.FAIL


def test_a_secret_in_the_prefix_fails(monkeypatch):
    _serve(monkeypatch, FakeResponse([b"key hf_" + b"B" * 24 + b"\n"]))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.FAIL
    assert "hf_" + "B" * 24 not in checks[0].detail


def test_an_http_error_is_unverified(monkeypatch):
    exc = urllib.error.HTTPError(
        "https://example.invalid/logs", 503, "unavailable", {}, io.BytesIO(b"nope"))
    _serve_error(monkeypatch, exc)

    checks = vp.check_logs("token")

    assert checks[0].status == vp.UNVERIFIED
    assert "503" in checks[0].detail


def test_a_connection_error_is_unverified(monkeypatch):
    _serve_error(monkeypatch, urllib.error.URLError("connection refused"))

    checks = vp.check_logs("token")

    assert checks[0].status == vp.UNVERIFIED


def test_no_token_means_logs_are_not_read():
    checks = vp.check_logs("")

    assert checks[0].status == vp.UNVERIFIED
    assert "no Hugging Face token" in checks[0].detail
