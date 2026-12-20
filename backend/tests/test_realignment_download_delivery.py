"""RA-AC-30: downloads count only after a complete binary delivery."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select

from app.models import Artifact, Download, UsageFact


def _replace_seed_artifact(app, content: bytes) -> None:
    session = app.state.session_factory()
    try:
        artifact = session.get(Artifact, "art_sheet")
        assert artifact is not None
        path = Path(app.state.settings.storage_dir).resolve() / artifact.object_ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        artifact.size_bytes = len(content)
        artifact.sha256 = sha256(content).hexdigest()
        session.commit()
    finally:
        session.close()


def _delivery_state(app, download_id: str) -> tuple[str, list[dict]]:
    session = app.state.session_factory()
    try:
        download = session.get(Download, download_id)
        assert download is not None
        facts = session.scalars(
            select(UsageFact).where(
                UsageFact.type == "DOWNLOAD_COMPLETED",
                UsageFact.source_ref == download_id,
            )
        ).all()
        return download.status, [
            {
                "id": fact.id,
                "person_id": fact.person_id,
                "channel": fact.channel,
                "execution_id": fact.execution_id,
            }
            for fact in facts
        ]
    finally:
        session.close()


async def _interrupt_after_first_chunk(
    asgi_app,
    *,
    path: str,
    cookie_header: str,
) -> list[bytes]:
    delivered: list[bytes] = []
    request_started = False
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"testserver"),
            (b"cookie", cookie_header.encode("latin-1")),
        ],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }

    async def receive():
        nonlocal request_started
        if not request_started:
            request_started = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] != "http.response.body":
            return
        body = message.get("body") or b""
        if body:
            delivered.append(bytes(body))
            raise ConnectionResetError("simulated client disconnect")

    try:
        await asyncio.wait_for(asgi_app(scope, receive, send), timeout=5)
    except BaseException:
        pass
    return delivered


def test_interrupted_download_is_not_counted_and_full_retry_counts_once(api, app):
    content = (b"easyhub-download-chunk-" * 12000)
    assert len(content) > 4 * 64 * 1024
    _replace_seed_artifact(app, content)

    api.login("p_zhou")
    grant = api.post(
        "/tools/t_sheet/downloads",
        json={"version_id": "v_12"},
    ).json()
    download_id = grant["download_id"]
    assert _delivery_state(app, download_id) == ("PENDING", [])

    cookie_header = "; ".join(
        f"{name}={value}" for name, value in api.client.cookies.items()
    )
    delivered = asyncio.run(
        _interrupt_after_first_chunk(
            api.client.app,
            path=f"/api/v1/downloads/{download_id}/content",
            cookie_header=cookie_header,
        )
    )
    assert delivered, "interrupted stream should deliver at least the first chunk"
    assert b"".join(delivered) != content
    assert _delivery_state(app, download_id) == ("PENDING", [])

    retry = api.client.get(grant["content_path"])
    assert retry.status_code == 200
    assert retry.content == content
    assert retry.headers["content-length"] == str(len(content))
    assert retry.headers["x-content-size"] == str(len(content))
    assert retry.headers["x-content-sha256"] == sha256(content).hexdigest()
    status, facts = _delivery_state(app, download_id)
    assert status == "COMPLETED"
    assert len(facts) == 1
    assert facts[0]["person_id"] == "p_zhou"
    assert facts[0]["channel"] == "WEB"
    assert facts[0]["execution_id"] == download_id

    second_full = api.client.get(grant["content_path"])
    assert second_full.status_code == 200
    assert second_full.content == content
    status, facts_after_replay = _delivery_state(app, download_id)
    assert status == "COMPLETED"
    assert facts_after_replay == facts
