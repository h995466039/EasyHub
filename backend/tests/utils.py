from __future__ import annotations

import itertools
import uuid


class Api:
    """Thin test client that logs in and attaches idempotency keys."""

    def __init__(self, client):
        self.client = client
        self._counter = itertools.count(1)
        self.person = None

    def login(self, person_id: str):
        self.client.post("/api/v1/auth/logout")
        response = self.client.post(
            "/api/v1/auth/dev-login", json={"person_id": person_id}
        )
        assert response.status_code == 200, response.text
        self.person = person_id
        return response

    def logout(self):
        self.person = None
        return self.client.post("/api/v1/auth/logout")

    def key(self) -> str:
        return f"test-{next(self._counter)}-{uuid.uuid4().hex[:8]}"

    def headers(self, key: str | None = None, **extra) -> dict:
        headers = {"Idempotency-Key": key or self.key()}
        headers.update(extra)
        return headers

    def get(self, path: str, **kwargs):
        return self.client.get(f"/api/v1{path}", **kwargs)

    def post(self, path: str, json=None, key: str | None = None, headers=None, **kwargs):
        merged = self.headers(key)
        if headers:
            merged.update(headers)
        return self.client.post(f"/api/v1{path}", json=json, headers=merged, **kwargs)

    def put(self, path: str, json=None, key: str | None = None, headers=None, **kwargs):
        merged = self.headers(key)
        if headers:
            merged.update(headers)
        return self.client.put(f"/api/v1{path}", json=json, headers=merged, **kwargs)

    def patch(self, path: str, json=None, key: str | None = None, headers=None, **kwargs):
        merged = self.headers(key)
        if headers:
            merged.update(headers)
        return self.client.patch(f"/api/v1{path}", json=json, headers=merged, **kwargs)

    def delete(self, path: str, key: str | None = None, headers=None, **kwargs):
        merged = self.headers(key)
        if headers:
            merged.update(headers)
        return self.client.delete(f"/api/v1{path}", headers=merged, **kwargs)


def etag(revision: int) -> str:
    return f'"{revision}"'


def score_entries(app, **filters):
    from app.models import ScoreEntry

    session = app.state.session_factory()
    try:
        rows = session.query(ScoreEntry).all()
        result = []
        for row in rows:
            if all(getattr(row, key) == value for key, value in filters.items()):
                result.append(row)
        return result
    finally:
        session.close()


def download_rows(app, **filters):
    from app.models import Download

    session = app.state.session_factory()
    try:
        rows = session.query(Download).all()
        return [
            row for row in rows if all(getattr(row, key) == value for key, value in filters.items())
        ]
    finally:
        session.close()
