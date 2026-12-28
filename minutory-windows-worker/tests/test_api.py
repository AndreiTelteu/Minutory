from __future__ import annotations

import hashlib
import traceback
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
from conftest import response

from minutory_worker.api import (
    ApiError,
    HttpxTransport,
    MeetingState,
    RequestTimeout,
    TransportFailure,
    WorkerApiClient,
    _retry_after_seconds,
)
from minutory_worker.config import ConfigError


class RecordingTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def request(self, method, url, **kwargs):
        file_bytes = None
        if kwargs["files"]:
            file_bytes = next(iter(kwargs["files"].values()))[1].read()
        self.calls.append({"method": method, "url": url, "file_bytes": file_bytes, **kwargs})
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def meeting_response(item, *, artifacts=None):
    return {
        "data": {
            "id": 91,
            "worker_item_id": item.item_id,
            "client_id": item.client_id,
            "title": item.title,
            "meeting_at": "2026-07-10T10:03:47+00:00",
            "duration_seconds": item.duration_seconds,
            "status": "pending",
            "start_transcript_server": False,
            "artifacts": artifacts
            or {
                name: {"uploaded": False, "sha256": None, "bytes": None, "uploaded_at": None}
                for name in ("video", "audio", "transcript", "speakers")
            },
        }
    }


def test_exact_paths_payload_auth_and_forced_false(item) -> None:
    transport = RecordingTransport(
        [
            response(200, {"data": [{"id": 1, "name": "Client"}]}),
            response(201, meeting_response(item)),
            response(200, meeting_response(item)),
        ]
    )
    client = WorkerApiClient("https://example.test/", "secret-test-token", transport)
    assert client.list_clients()[0]["name"] == "Client"
    created = client.create_meeting(item)
    assert isinstance(created, MeetingState)
    assert created.id == 91
    reconciled = client.reconcile(91)
    assert reconciled.id == 91
    assert [call["url"] for call in transport.calls] == [
        "https://example.test/api/v1/worker/clients",
        "https://example.test/api/v1/worker/meetings",
        "https://example.test/api/v1/worker/meetings/91",
    ]
    assert transport.calls[1]["json_body"]["start_transcript_server"] is False
    timeout = transport.calls[0]["timeout"]
    assert isinstance(timeout, RequestTimeout)
    assert timeout.connect == 10
    assert timeout.read == 120
    assert transport.calls[0]["headers"]["X-Token"] == "secret-test-token"
    assert "Authorization" not in transport.calls[0]["headers"]
    assert "secret-test-token" not in repr(client)


def duplicate_response(**overrides):
    return {
        "id": 12,
        "worker_item_id": None,
        "title": "Planning",
        "client_name": "Acme",
        "meeting_at": "2026-07-10T10:03:47+00:00",
        "status": "completed",
        **overrides,
    }


def test_duplicate_lookup_posts_start_times_in_batches() -> None:
    transport = RecordingTransport(
        [response(200, {"data": [duplicate_response()]}), response(200, {"data": []})]
    )
    client = WorkerApiClient("https://example.test", "token", transport)
    times = [f"2026-07-10T13:{index // 60:02d}:{index % 60:02d}+03:00" for index in range(201)]
    (meeting,) = client.find_meetings_starting_at(times)
    assert (meeting.id, meeting.title, meeting.client_name) == (12, "Planning", "Acme")
    assert {call["url"] for call in transport.calls} == {
        "https://example.test/api/v1/worker/meetings/duplicates"
    }
    assert [call["json_body"]["meeting_at"] for call in transport.calls] == [times[:200], times[200:]]


def test_duplicate_lookup_is_not_retried() -> None:
    transport = RecordingTransport([response(429, {"error": {"code": "rate_limit_exceeded"}})])
    client = WorkerApiClient("https://example.test", "token", transport)
    with pytest.raises(ApiError, match="429"):
        client.find_meetings_starting_at(["2026-07-10T10:03:47Z"])
    assert len(transport.calls) == 1


@pytest.mark.parametrize(
    "data",
    [
        None,
        ["bad"],
        [duplicate_response(id="12")],
        [duplicate_response(title=None)],
        [duplicate_response(meeting_at="2026-07-10 10:03:47")],
        [duplicate_response(worker_item_id="nope")],
    ],
)
def test_duplicate_lookup_rejects_malformed_responses(data) -> None:
    client = WorkerApiClient(
        "https://example.test", "token", RecordingTransport([response(200, {"data": data})])
    )
    with pytest.raises(ApiError) as caught:
        client.find_meetings_starting_at(["2026-07-10T10:03:47Z"])
    assert caught.value.code == "invalid_response"


def test_optional_basic_auth_and_custom_header_apply_to_every_request(item) -> None:
    transport = RecordingTransport(
        [
            response(200, {"data": [{"id": 1, "name": "Client"}]}),
            response(201, meeting_response(item)),
        ]
    )
    client = WorkerApiClient(
        "https://example.test",
        "worker-api-token",
        transport,
        basic_auth_username="worker-user",
        basic_auth_password="worker-password",
        custom_header_key="X-Api-Key",
        custom_header_value="custom-secret",
    )
    client.list_clients()
    client.create_meeting(item)
    expected_basic = "Basic d29ya2VyLXVzZXI6d29ya2VyLXBhc3N3b3Jk"
    for call in transport.calls:
        assert call["headers"]["Authorization"] == expected_basic
        assert call["headers"]["X-Token"] == "worker-api-token"
        assert call["headers"]["X-Api-Key"] == "custom-secret"
    assert "worker-api-token" not in repr(client)
    assert "worker-password" not in repr(client)


def test_unauthenticated_requests_are_allowed() -> None:
    transport = RecordingTransport([response(200, {"data": []})])
    client = WorkerApiClient("https://example.test", "", transport)
    assert client.list_clients() == []
    assert "Authorization" not in transport.calls[0]["headers"]


def test_custom_header_auth_works_without_api_token() -> None:
    transport = RecordingTransport([response(200, {"data": []})])
    client = WorkerApiClient(
        "https://example.test",
        "",
        transport,
        custom_header_key="X-Gateway-Token",
        custom_header_value="custom-secret",
    )
    assert client.list_clients() == []
    assert "Authorization" not in transport.calls[0]["headers"]
    assert transport.calls[0]["headers"]["X-Gateway-Token"] == "custom-secret"


def test_optional_auth_values_are_redacted_from_errors() -> None:
    basic_user = "worker-user"
    basic_password = "worker-password"
    header_value = "custom-secret"
    transport = RecordingTransport(
        [TransportFailure(f"failed {basic_user} {basic_password} {header_value}")] * 3
    )
    client = WorkerApiClient(
        "https://example.test",
        "",
        transport,
        basic_auth_username=basic_user,
        basic_auth_password=basic_password,
        custom_header_key="X-Gateway-Token",
        custom_header_value=header_value,
        sleeper=lambda _: None,
    )
    with pytest.raises(ApiError) as caught:
        client.list_clients()
    assert basic_user not in str(caught.value)
    assert basic_password not in str(caught.value)
    assert header_value not in str(caught.value)


def test_artifact_upload_retries_stream_from_start(tmp_path: Path) -> None:
    path = tmp_path / "audio.wav"
    path.write_bytes(b"artifact")
    transport = RecordingTransport(
        [
            response(503, {"error": {"code": "busy", "message": "Retry"}}, {"Retry-After": "0"}),
            response(200, {"data": {"state": "uploaded", "sha256": "a" * 64, "bytes": 8}}),
        ]
    )
    client = WorkerApiClient("https://example.test", "token", transport, sleeper=lambda _: None)
    result = client.upload_artifact(12, "audio", path)
    assert result.state == "uploaded"
    assert [call["file_bytes"] for call in transport.calls] == [b"artifact", b"artifact"]
    assert transport.calls[0]["url"].endswith("/meetings/12/artifacts/audio")
    assert transport.calls[0]["data"] is None


@pytest.mark.parametrize(
    ("extension", "media_type"),
    [
        (".mp4", "video/mp4"),
        (".mov", "video/quicktime"),
        (".avi", "video/x-msvideo"),
        (".webm", "video/webm"),
    ],
)
def test_every_advertised_video_extension_has_exact_api_mime(
    tmp_path: Path, extension: str, media_type: str
) -> None:
    path = tmp_path / f"video{extension}"
    path.write_bytes(b"video")
    transport = RecordingTransport(
        [response(200, {"data": {"state": "uploaded", "sha256": "a" * 64, "bytes": 5}})]
    )
    WorkerApiClient("https://example.test", "token", transport).upload_artifact(1, "video", path)
    assert transport.calls[0]["files"]["file"][2] == media_type


@pytest.mark.parametrize("status", [401, 409, 422])
def test_permanent_errors_are_not_retried(status: int) -> None:
    transport = RecordingTransport(
        [response(status, {"error": {"code": "permanent", "message": "No retry"}})]
    )
    client = WorkerApiClient("https://example.test", "token", transport)
    with pytest.raises(ApiError) as caught:
        client.list_clients()
    assert not caught.value.transient
    assert len(transport.calls) == 1


def test_transient_transport_and_server_errors_retry_and_redact() -> None:
    token = "token-never-log"
    transport = RecordingTransport(
        [
            TransportFailure(f"failed with {token}"),
            response(500, {"error": {"code": "server_error", "message": f"bad {token}"}}),
            response(200, {"data": []}),
        ]
    )
    client = WorkerApiClient("https://example.test", token, transport, sleeper=lambda _: None)
    assert client.list_clients() == []
    failing = RecordingTransport([TransportFailure(f"failed {token}")] * 3)
    client = WorkerApiClient("https://example.test", token, failing, sleeper=lambda _: None)
    with pytest.raises(ApiError) as caught:
        client.list_clients()
    assert token not in str(caught.value)
    assert token not in repr(caught.value)


def test_reconcile_rejects_malformed_response(item) -> None:
    client = WorkerApiClient(
        "https://example.test", "token", RecordingTransport([response(200, {"data": {"id": 1}})])
    )
    with pytest.raises(ApiError, match="invalid worker item UUID"):
        client.reconcile(1)


def test_reconcile_requires_explicit_local_transcription_ownership(item) -> None:
    payload = meeting_response(item)
    payload["data"]["start_transcript_server"] = None
    client = WorkerApiClient("https://example.test", "token", RecordingTransport([response(200, payload)]))
    with pytest.raises(ApiError, match="ownership"):
        client.reconcile(91)


def test_reconcile_accepts_missing_file_with_durable_hash_metadata(item) -> None:
    payload = meeting_response(item)
    payload["data"]["artifacts"]["video"] = {
        "uploaded": False,
        "sha256": "a" * 64,
        "bytes": 123,
        "uploaded_at": "2026-07-26T10:00:00+00:00",
    }
    client = WorkerApiClient(
        "https://example.test",
        "fake-token",
        RecordingTransport([response(200, payload)]),
    )
    state = client.reconcile(91)
    assert not state.artifacts["video"].uploaded
    assert state.artifacts["video"].sha256 == "a" * 64


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", 0),
        ("id", True),
        ("id", "91"),
        ("worker_item_id", "00000000-0000-4000-8000-000000000000"),
        ("worker_item_id", None),
        ("client_id", 99),
        ("title", "Different"),
        ("meeting_at", "2026-07-10T10:03:48+00:00"),
        ("duration_seconds", 99),
        ("start_transcript_server", True),
    ],
)
def test_create_rejects_malformed_or_mismatched_immutable_metadata(item, field, value) -> None:
    payload = meeting_response(item)
    payload["data"][field] = value
    transport = RecordingTransport([response(201, payload)])
    client = WorkerApiClient("https://example.test", "fake-token", transport)
    with pytest.raises(ApiError):
        client.create_meeting(item)
    assert len(transport.calls) == 1
    assert transport.calls[0]["url"].endswith("/meetings")


def test_retry_after_wait_is_honored_up_to_a_limit() -> None:
    waits: list[float] = []
    transport = RecordingTransport(
        [
            response(429, {}, {"Retry-After": "45"}),
            response(503, {}, {"Retry-After": "3600"}),
            response(200, {"data": []}),
        ]
    )
    client = WorkerApiClient("https://example.test", "token", transport, sleeper=waits.append)
    assert client.list_clients() == []
    assert waits == [45, 120]


def test_retry_after_delta_and_http_dates() -> None:
    now = datetime(2026, 7, 26, 10, 0, tzinfo=UTC)
    assert _retry_after_seconds("12", now=now) == 12
    assert _retry_after_seconds(format_datetime(now + timedelta(seconds=45), usegmt=True), now=now) == 45
    assert _retry_after_seconds(format_datetime(now - timedelta(seconds=5), usegmt=True), now=now) == 0
    assert _retry_after_seconds("not-a-date", now=now) is None


def test_api_client_rejects_non_loopback_plain_http() -> None:
    with pytest.raises(ConfigError, match="loopback"):
        WorkerApiClient("http://example.test", "fake-token", RecordingTransport([]))
    WorkerApiClient("http://127.0.0.2:8000", "fake-token", RecordingTransport([]))


def test_httpx_multipart_retry_rewinds_full_file_and_maps_timeouts(tmp_path: Path) -> None:
    artifact = b"full-artifact-content"
    path = tmp_path / "audio.wav"
    path.write_bytes(artifact)
    digest = hashlib.sha256(artifact).hexdigest()
    bodies: list[bytes] = []
    timeout_extensions: list[dict[str, float]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.read())
        timeout_extensions.append(request.extensions["timeout"])
        if len(bodies) == 1:
            return httpx.Response(
                503,
                json={"error": {"code": "busy", "message": "retry"}},
                headers={"Retry-After": "0"},
            )
        return httpx.Response(
            200,
            json={"data": {"state": "uploaded", "sha256": digest, "bytes": len(artifact)}},
        )

    httpx_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = WorkerApiClient(
        "https://example.test",
        "fake-token",
        HttpxTransport(httpx_client),
        connect_timeout=7,
        upload_timeout=321,
        sleeper=lambda _: None,
    )
    result = client.upload_artifact(12, "audio", path)
    assert result.sha256 == digest
    assert len(bodies) == 2
    assert all(body.count(artifact) == 1 for body in bodies)
    assert all(timeout["connect"] == 7 and timeout["read"] == 321 for timeout in timeout_extensions)


def test_httpx_transport_discards_raw_exception_message_and_cause() -> None:
    token = "exact-token-value-never-display"

    def handler(request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"failed X-Token: {request.headers['x-token']}")

    client = WorkerApiClient(
        "https://example.test",
        token,
        HttpxTransport(httpx.Client(transport=httpx.MockTransport(handler))),
        max_attempts=1,
    )
    with pytest.raises(ApiError) as caught:
        client.list_clients()
    rendered = "".join(
        traceback.format_exception(type(caught.value), caught.value, caught.value.__traceback__)
    )
    assert token not in str(caught.value)
    assert token not in repr(caught.value)
    assert token not in rendered
