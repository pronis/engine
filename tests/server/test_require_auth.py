"""``security.require_auth`` — a missing credential refuses instead of opening.

Off (the default) this is upstream: with no ``[server.auth] api_key`` the
server attaches no auth middleware, and every ``/v1/*``, ``/api/*`` and
``/metrics`` route answers any local caller — including
``/v1/approvals/{id}/approve``, which lets a caller answer the approval that
was gating it. On, those paths answer 401 rather than serving unauthenticated.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.app import create_app  # noqa: E402
from openjarvis.server.auth_middleware import AuthMiddleware  # noqa: E402

KEY = "oj_sk_test123"


def _engine():
    engine = MagicMock()
    engine.engine_id = "mock"
    engine.health.return_value = True
    engine.list_models.return_value = ["test-model"]
    return engine


def _config(require_auth=False):
    from openjarvis.core.config import JarvisConfig

    cfg = JarvisConfig()
    cfg.analytics.enabled = False
    cfg.traces.enabled = False
    cfg.security.require_auth = require_auth
    return cfg


def _client(*, require_auth=False, api_key="", config=None):
    app = create_app(
        _engine(),
        "test-model",
        config=_config(require_auth) if config is None else config,
        api_key=api_key,
    )
    return TestClient(app)


def _bare(api_key="", require_auth=False):
    """The middleware alone, over two routes: one protected, one not."""
    app = FastAPI()
    app.add_middleware(AuthMiddleware, api_key=api_key, require_auth=require_auth)

    @app.get("/v1/models")
    async def models():
        return {"models": []}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return TestClient(app)


class TestFlagOffIsUpstream:
    def test_no_key_serves_v1_open(self):
        """The measured finding, pinned: this is what upstream does today."""
        assert _client().get("/v1/models").status_code == 200

    def test_no_key_warns_that_auth_is_absent(self, caplog):
        with caplog.at_level(logging.WARNING, logger="openjarvis.server.app"):
            _client()
        assert any("without authentication" in r.message for r in caplog.records)

    def test_key_still_gates_and_admits(self):
        client = _client(api_key=KEY)
        assert client.get("/v1/models").status_code == 401
        assert (
            client.get(
                "/v1/models", headers={"Authorization": f"Bearer {KEY}"}
            ).status_code
            == 200
        )

    def test_key_set_does_not_warn(self, caplog):
        with caplog.at_level(logging.WARNING, logger="openjarvis.server.app"):
            _client(api_key=KEY)
        assert not any("without authentication" in r.message for r in caplog.records)

    def test_no_config_at_all_is_off_and_does_not_crash(self):
        """``config`` is optional upstream; reading the flag must not assume it."""
        app = create_app(_engine(), "test-model", api_key="")
        assert TestClient(app).get("/v1/models").status_code == 200


class TestFlagOnWithNoCredential:
    def test_v1_refuses(self):
        resp = _client(require_auth=True).get("/v1/models")
        assert resp.status_code == 401
        assert "no credential" in resp.json()["detail"].lower()

    def test_metrics_refuses(self):
        assert _client(require_auth=True).get("/metrics").status_code == 401

    def test_health_stays_open(self):
        assert _client(require_auth=True).get("/health").status_code == 200

    def test_a_bearer_token_does_not_help(self):
        resp = _client(require_auth=True).get(
            "/v1/models", headers={"Authorization": f"Bearer {KEY}"}
        )
        assert resp.status_code == 401

    def test_cors_preflight_is_not_refused(self):
        app = create_app(
            _engine(),
            "test-model",
            config=_config(True),
            api_key="",
            cors_origins=["https://example.com"],
        )
        resp = TestClient(app).options(
            "/v1/models",
            headers={
                "Origin": "https://example.com",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.status_code != 401

    def test_a_non_true_value_does_not_turn_it_on(self):
        cfg = _config()
        cfg.security.require_auth = "yes"
        assert _client(config=cfg).get("/v1/models").status_code == 200


class TestFlagOnWithACredential:
    def test_valid_key_admitted(self):
        client = _client(require_auth=True, api_key=KEY)
        resp = client.get("/v1/models", headers={"Authorization": f"Bearer {KEY}"})
        assert resp.status_code == 200

    def test_wrong_key_is_invalid_not_missing_credential(self):
        client = _client(require_auth=True, api_key=KEY)
        resp = client.get("/v1/models", headers={"Authorization": "Bearer wrong"})
        assert resp.status_code == 401
        assert "invalid" in resp.json()["detail"].lower()


class TestMiddlewareAlone:
    def test_keyless_and_flagless_is_a_passthrough(self):
        assert _bare().get("/v1/models").status_code == 200

    def test_keyless_with_the_flag_refuses_only_protected_paths(self):
        client = _bare(require_auth=True)
        assert client.get("/v1/models").status_code == 401
        assert client.get("/health").status_code == 200
