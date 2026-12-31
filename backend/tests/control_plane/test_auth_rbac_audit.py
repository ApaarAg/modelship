"""Tests for Milestone 9 Stage 3 & 11: Authentication, RBAC, rate limiting, and audit logs."""

import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from modelship.control_plane.app import create_control_plane_app
from modelship.control_plane.config import ControlPlaneSettings
from modelship.control_plane.repositories import AuditLogRepository, AuthRepository
from modelship.control_plane.security.authentication import (
    create_access_token,
    hash_password,
    verify_password,
)
from modelship.control_plane.services.audit_service import AuditService
from modelship.control_plane.services.auth_service import AuthService
from modelship.deploy.db import create_db_engine, run_migrations


def _seed_users(db_url: str, *, jwt_secret: str) -> None:
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        svc = AuthService(
            auth_repo=AuthRepository(sf),
            audit_service=AuditService(AuditLogRepository(sf)),
            jwt_secret=jwt_secret,
            jwt_issuer="modelship-control-plane",
            access_ttl_seconds=60,
            refresh_ttl_seconds=3600,
        )
        svc.create_user(username="viewer_u", password="ViewerPassword123!", role="viewer")
        svc.create_user(username="operator_u", password="OperatorPassword123!", role="operator")
        svc.create_user(username="approver_u", password="ApproverPassword123!", role="approver")
    finally:
        eng.dispose()


def test_password_hashing_and_jwt_auth_flow(tmp_path: Path) -> None:
    # scrypt verification
    digest = hash_password("MyStrongPass123!")
    assert digest.startswith("scrypt$")
    assert verify_password("MyStrongPass123!", digest) is True
    assert verify_password("wrong", digest) is False

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_auth.db').as_posix()}"
    run_migrations(db_url)
    secret = "test-control-plane-jwt-secret-32chars!"
    _seed_users(db_url, jwt_secret=secret)

    cfg = ControlPlaneSettings(
        environment="test",
        database_url=db_url,
        jwt_secret=secret,
        auth_rate_limit_requests=6,
        auth_rate_limit_window_seconds=60,
    )
    app = create_control_plane_app(cfg)
    with TestClient(app) as client:
        # Unauthenticated /v1/auth/me rejected
        assert client.get("/v1/auth/me").status_code == 401
        assert (
            client.get("/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"}).status_code
            == 401
        )

        # Bad password fails cleanly with 401 and records DENIED audit log
        bad_login = client.post(
            "/v1/auth/login",
            json={"username": "viewer_u", "password": "wrong-password"},
        )
        assert bad_login.status_code == 401

        # Valid login returns short-lived JWT + refresh token
        ok_login = client.post(
            "/v1/auth/login",
            json={"username": "approver_u", "password": "ApproverPassword123!"},
        )
        assert ok_login.status_code == 200
        toks = ok_login.json()
        assert toks["user"]["role"] == "approver"
        assert "password" not in str(toks).lower()

        me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {toks['access_token']}"})
        assert me.status_code == 200
        assert me.json()["username"] == "approver_u"

        # Refresh token rotation invalidates old refresh token and issues new pair
        ref = client.post("/v1/auth/refresh", json={"refresh_token": toks["refresh_token"]})
        assert ref.status_code == 200
        new_toks = ref.json()
        assert new_toks["refresh_token"] != toks["refresh_token"]

        reuse_old = client.post("/v1/auth/refresh", json={"refresh_token": toks["refresh_token"]})
        assert reuse_old.status_code == 401

        # Logout revokes active session immediately (even existing access token rejected)
        out = client.post(
            "/v1/auth/logout",
            headers={"Authorization": f"Bearer {new_toks['access_token']}"},
        )
        assert out.status_code == 200
        assert out.json()["revoked"] is True

        post_logout = client.get(
            "/v1/auth/me",
            headers={"Authorization": f"Bearer {new_toks['access_token']}"},
        )
        assert post_logout.status_code == 401


def test_rbac_enforcement_expired_token_rate_limit_and_audit_trail(tmp_path: Path) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_rbac.db').as_posix()}"
    run_migrations(db_url)
    secret = "test-control-plane-jwt-secret-32chars!"
    _seed_users(db_url, jwt_secret=secret)

    cfg = ControlPlaneSettings(
        environment="test",
        database_url=db_url,
        jwt_secret=secret,
        auth_rate_limit_requests=4,
        auth_rate_limit_window_seconds=60,
    )
    app = create_control_plane_app(cfg)
    with TestClient(app) as client:
        v_tok = client.post(
            "/v1/auth/login", json={"username": "viewer_u", "password": "ViewerPassword123!"}
        ).json()["access_token"]
        o_tok = client.post(
            "/v1/auth/login",
            json={"username": "operator_u", "password": "OperatorPassword123!"},
        ).json()["access_token"]
        a_tok = client.post(
            "/v1/auth/login",
            json={"username": "approver_u", "password": "ApproverPassword123!"},
        ).json()["access_token"]

        # Viewer & operator cannot read audit logs or create users (403 Forbidden)
        assert (
            client.get("/v1/audit-logs", headers={"Authorization": f"Bearer {v_tok}"}).status_code
            == 403
        )
        assert (
            client.get("/v1/audit-logs", headers={"Authorization": f"Bearer {o_tok}"}).status_code
            == 403
        )
        assert (
            client.post(
                "/v1/auth/users",
                headers={"Authorization": f"Bearer {o_tok}"},
                json={"username": "new_u", "password": "Password123!", "role": "viewer"},
            ).status_code
            == 403
        )

        # Approver succeeds and denial events appear in audit trail
        created = client.post(
            "/v1/auth/users",
            headers={"Authorization": f"Bearer {a_tok}"},
            json={"username": "new_viewer", "password": "Password123!", "role": "viewer"},
        )
        assert created.status_code == 201

        audits = client.get(
            "/v1/audit-logs?action=authorization.denied",
            headers={"Authorization": f"Bearer {a_tok}"},
        )
        assert audits.status_code == 200
        assert audits.json()["pagination"]["total"] >= 3

        # Expired JWT rejected with 401
        expired = create_access_token(
            user_id="usr_exp",
            username="viewer_u",
            role="viewer",
            session_id="ses_exp",
            secret=secret,
            issuer="modelship-control-plane",
            ttl_seconds=-5,
        )
        time.sleep(0.02)
        assert (
            client.get("/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code
            == 401
        )

        # Rate limiter triggers 429 on 5th login attempt
        r4 = client.post("/v1/auth/login", json={"username": "viewer_u", "password": "wrong"})
        assert r4.status_code == 401
        r5 = client.post("/v1/auth/login", json={"username": "viewer_u", "password": "wrong"})
        assert r5.status_code == 429
        assert r5.json()["error_code"] == "rate_limit_exceeded"


def test_concurrent_refresh_atomic_and_nested_audit_redaction(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    db_url = f"sqlite+pysqlite:///{(tmp_path / 'cp_audit_race.db').as_posix()}"
    run_migrations(db_url)
    secret = "audit-test-jwt-secret-min-32-chars!!"
    _seed_users(db_url, jwt_secret=secret)

    # Verify recursive redaction of nested secrets in audit details
    eng = create_db_engine(db_url)
    sf = sessionmaker(bind=eng, expire_on_commit=False)
    try:
        audit_repo = AuditLogRepository(sf)
        AuditService(audit_repo).record(
            actor_id="usr_1",
            actor_role="approver",
            action="test.redact",
            resource_type="test",
            resource_id="res_1",
            outcome="SUCCESS",
            request_id="req_nested",
            details={
                "safe_key": "ok",
                "nested": {"password": "pw", "api_token": "tok", "ok": 1},
                "items": [{"private_key": "pem"}],
            },
        )
        rows, _ = audit_repo.list_events(action="test.redact", limit=5, offset=0)
        assert len(rows) == 1
        det = rows[0]["details"]
        assert det["safe_key"] == "ok"
        assert det["nested"]["password"] == "[REDACTED]"
        assert det["nested"]["api_token"] == "[REDACTED]"
        assert det["nested"]["ok"] == 1
        assert det["items"][0]["private_key"] == "[REDACTED]"
    finally:
        eng.dispose()

    app = create_control_plane_app(
        ControlPlaneSettings(
            environment="test",
            database_url=db_url,
            jwt_secret=secret,
            auth_rate_limit_requests=50,
            write_rate_limit_requests=50,
        )
    )
    with TestClient(app) as client:
        login = client.post(
            "/v1/auth/login",
            json={"username": "viewer_u", "password": "ViewerPassword123!"},
        )
        assert login.status_code == 200
        refresh_tok = login.json()["refresh_token"]

        def _do_refresh() -> int:
            return client.post(
                "/v1/auth/refresh",
                json={"refresh_token": refresh_tok},
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: _do_refresh(), range(2)))
        assert sorted(statuses) == [200, 401]
