"""Tests for the v0.3.2 hardening work: login throttling, session cleanup,
job pruning, strict input validation and security headers."""
from __future__ import annotations

import io
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as news_app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    workspace = tmp_path / "workspace"
    projects = workspace / "projects"
    workspace.mkdir(parents=True)
    projects.mkdir()
    monkeypatch.setattr(news_app, "WORKSPACE", workspace)
    monkeypatch.setattr(news_app, "PROJECTS_DIR", projects)
    monkeypatch.setattr(news_app, "AUTH_DB", workspace / "auth.sqlite3")
    news_app.init_db()
    with TestClient(news_app.app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_global_state():
    """Keep module-level caches isolated between tests."""
    yield
    news_app.LOGIN_FAILURES.clear()
    with news_app.JOBS_LOCK:
        news_app.JOBS.clear()


def create_admin(client: TestClient) -> None:
    response = client.post(
        "/api/auth/setup",
        json={"username": "adminuser", "password": "Strong-test-password-123"},
    )
    assert response.status_code == 200, response.text


def create_project(client: TestClient, title: str = "پروژه آزمون") -> str:
    created = client.post("/api/projects", json={"title": title})
    assert created.status_code == 200, created.text
    return created.json()["id"]


def test_health_reports_new_version(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["version"] == "0.3.2"


def test_security_headers_are_added(client: TestClient):
    response = client.get("/api/health")
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"
    assert response.headers.get("referrer-policy") == "no-referrer"


def test_invalid_graphics_colors_are_ignored(client: TestClient):
    create_admin(client)
    pid = create_project(client)
    updated = client.put(
        f"/api/projects/{pid}",
        json={"graphics": {"primary": "red; background-image:url(x)", "accent": "javascript:alert(1)", "headline": "تیتر"}},
    )
    assert updated.status_code == 200, updated.text
    data = updated.json()
    assert data["graphics"]["primary"] == "#15344A"
    assert data["graphics"]["accent"] == "#E34C5A"
    assert data["graphics"]["headline"] == "تیتر"


def test_valid_graphics_colors_are_normalized(client: TestClient):
    create_admin(client)
    pid = create_project(client)
    updated = client.put(f"/api/projects/{pid}", json={"graphics": {"primary": "#12ab34"}})
    assert updated.status_code == 200, updated.text
    assert updated.json()["graphics"]["primary"] == "#12AB34"


def test_detect_silence_params_are_validated(client: TestClient):
    create_admin(client)
    pid = create_project(client)
    assert client.post(f"/api/projects/{pid}/detect-silence?noise_db=0").status_code == 400
    assert client.post(f"/api/projects/{pid}/detect-silence?noise_db=-200").status_code == 400
    assert client.post(f"/api/projects/{pid}/detect-silence?min_duration=0.05").status_code == 400
    assert client.post(f"/api/projects/{pid}/detect-silence?min_duration=500").status_code == 400
    response = client.post(f"/api/projects/{pid}/detect-silence?noise_db=-32&min_duration=0.6")
    assert response.status_code == 400
    assert "ویدئو" in response.json()["detail"]


def test_login_is_throttled_after_repeated_failures(client: TestClient):
    create_admin(client)
    client.post("/api/auth/logout")
    wrong = {"username": "adminuser", "password": "totally-wrong-password"}
    for _ in range(news_app.LOGIN_MAX_FAILURES):
        assert client.post("/api/auth/login", json=wrong).status_code == 401
    assert client.post("/api/auth/login", json=wrong).status_code == 429
    # Even the correct password stays blocked while the lockout window is active.
    blocked = client.post(
        "/api/auth/login",
        json={"username": "adminuser", "password": "Strong-test-password-123"},
    )
    assert blocked.status_code == 429


def test_successful_login_clears_failure_counter(client: TestClient):
    create_admin(client)
    client.post("/api/auth/logout")
    wrong = {"username": "adminuser", "password": "totally-wrong-password"}
    assert client.post("/api/auth/login", json=wrong).status_code == 401
    good = {"username": "adminuser", "password": "Strong-test-password-123"}
    assert client.post("/api/auth/login", json=good).status_code == 200
    # Counter is reset, so another wrong attempt is a normal 401, not a lockout.
    assert client.post("/api/auth/login", json=wrong).status_code == 401


def test_expired_sessions_are_pruned_on_new_login(client: TestClient):
    create_admin(client)
    with news_app.db() as connection:
        connection.execute(
            "INSERT OR REPLACE INTO sessions VALUES(?,?,?)",
            ("deadtokenhash", "adminuser", "2020-01-01T00:00:00"),
        )
        connection.commit()
    login = client.post(
        "/api/auth/login",
        json={"username": "adminuser", "password": "Strong-test-password-123"},
    )
    assert login.status_code == 200, login.text
    with news_app.db() as connection:
        row = connection.execute(
            "SELECT token_hash FROM sessions WHERE token_hash=?", ("deadtokenhash",)
        ).fetchone()
    assert row is None


def test_stale_finished_jobs_are_pruned(client: TestClient):
    stale_time = time.time() - news_app.JOB_TTL_SECONDS - 60
    with news_app.JOBS_LOCK:
        news_app.JOBS["stalejob"] = {
            "id": "stalejob", "status": "completed",
            "created_ts": stale_time, "finished_at": stale_time,
        }
        news_app.JOBS["activejob"] = {
            "id": "activejob", "status": "running", "created_ts": stale_time,
        }
    fresh = news_app.new_job("render", "deadbeef")
    assert fresh in news_app.JOBS
    assert "stalejob" not in news_app.JOBS
    assert "activejob" in news_app.JOBS


def test_job_registry_is_capped(client: TestClient):
    old = time.time() - 3600
    with news_app.JOBS_LOCK:
        for index in range(news_app.JOB_MAX_COUNT + 20):
            news_app.JOBS[f"job{index:04d}"] = {
                "id": f"job{index:04d}", "status": "completed",
                "created_ts": old + index, "finished_at": old,
            }
    news_app.new_job("render", "deadbeef")
    assert len(news_app.JOBS) <= news_app.JOB_MAX_COUNT
    assert "job0000" not in news_app.JOBS


def test_invalid_video_content_is_rejected(client: TestClient, tmp_path: Path):
    if not shutil.which("ffprobe"):
        pytest.skip("ffprobe is required for upload validation tests")
    create_admin(client)
    pid = create_project(client)
    junk = io.BytesIO(b"definitely not a real video payload" * 512)
    response = client.post(
        f"/api/projects/{pid}/upload",
        files={"file": ("fake.mp4", junk, "video/mp4")},
    )
    assert response.status_code == 400, response.text
    project = client.get(f"/api/projects/{pid}").json()
    assert project["source"] is None


def test_invalid_music_content_is_rejected(client: TestClient):
    if not shutil.which("ffprobe"):
        pytest.skip("ffprobe is required for upload validation tests")
    create_admin(client)
    pid = create_project(client)
    junk = io.BytesIO(b"definitely not a real audio payload" * 512)
    response = client.post(
        f"/api/projects/{pid}/music",
        files={"file": ("fake.mp3", junk, "audio/mpeg")},
    )
    assert response.status_code == 400, response.text
    project = client.get(f"/api/projects/{pid}").json()
    assert project["music"] is None
