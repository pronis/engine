"""Per-principal tokens: the middleware accepts either shared key or a caller.

Upstream authenticates one shared ``api_key``, so a service could establish
that its caller knew the secret and nothing else. ``[server.auth] token_dir``
(unset by default = upstream) names a directory holding one file per caller,
the file's name being the caller. Both credentials are accepted together, so
naming callers never costs an existing holder of the shared key its access,
and the caller that authenticated is recorded on ``request.state.principal``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="openjarvis[server] not installed")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.server.auth_middleware import (  # noqa: E402
    SHARED_KEY_PRINCIPAL,
    AuthMiddleware,
    check_bind_safety,
    presented_token,
    principal,
    read_tokens,
)

KEY = "oj_sk_shared"
TOKENS = {"gateway": "g-secret", "surface": "s-secret", "doctor": "d-secret"}


def _token_dir(tmp_path, tokens=None):
    directory = tmp_path / "tokens"
    directory.mkdir()
    for name, secret in (TOKENS if tokens is None else tokens).items():
        (directory / name).write_text(secret + "\n", encoding="utf-8")
    return directory


def _client(*, api_key="", tokens=None, require_auth=False):
    app = FastAPI()
    app.add_middleware(
        AuthMiddleware, api_key=api_key, require_auth=require_auth, tokens=tokens
    )

    @app.get("/v1/whoami")
    async def whoami(request: Request):
        return {"principal": getattr(request.state, "principal", None)}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return TestClient(app)


def _get(client, secret=None):
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    return client.get("/v1/whoami", headers=headers)


class TestReadTokens:
    def test_a_directory_of_files_is_the_store(self, tmp_path):
        assert read_tokens(_token_dir(tmp_path)) == TOKENS

    def test_unset_absent_and_empty_all_read_as_no_store(self, tmp_path):
        assert read_tokens("") == {}
        assert read_tokens(None) == {}
        assert read_tokens(tmp_path / "nope") == {}
        (tmp_path / "empty").mkdir()
        assert read_tokens(tmp_path / "empty") == {}

    def test_a_blank_file_is_not_a_principal(self, tmp_path):
        directory = _token_dir(tmp_path)
        (directory / "blank").write_text("   \n", encoding="utf-8")
        assert "blank" not in read_tokens(directory)

    def test_a_subdirectory_is_skipped(self, tmp_path):
        directory = _token_dir(tmp_path)
        (directory / "sub").mkdir()
        assert read_tokens(directory) == TOKENS

    def test_a_file_that_cannot_be_read_is_skipped(self, tmp_path):
        directory = _token_dir(tmp_path)
        unreadable = directory / "locked"
        unreadable.write_text("x", encoding="utf-8")
        unreadable.chmod(0o000)
        try:
            tokens = read_tokens(directory)
        finally:
            unreadable.chmod(0o600)
        assert "locked" not in tokens


class TestPrincipalContract:
    def test_names_the_caller_whose_token_was_presented(self):
        headers = {"Authorization": "Bearer s-secret"}
        assert principal(headers, TOKENS) == "surface"

    def test_unknown_and_absent_tokens_name_nobody(self):
        assert principal({"Authorization": "Bearer nope"}, TOKENS) is None
        assert principal({}, TOKENS) is None
        assert principal({"Authorization": "Bearer g-secret"}, {}) is None

    def test_only_bearer_is_a_credential(self):
        assert presented_token({"Authorization": "Basic g-secret"}) is None
        assert presented_token({"Authorization": "Bearer "}) is None
        assert presented_token({"Authorization": "Bearer g-secret"}) == "g-secret"


class TestUpstreamShapeUnchanged:
    def test_no_tokens_and_no_key_is_a_passthrough(self):
        assert _get(_client()).status_code == 200

    def test_the_shared_key_still_authenticates(self):
        client = _client(api_key=KEY)
        assert _get(client).status_code == 401
        assert _get(client, "wrong").status_code == 401
        resp = _get(client, KEY)
        assert resp.status_code == 200
        assert resp.json()["principal"] == SHARED_KEY_PRINCIPAL

    def test_bind_safety_still_refuses_a_bare_non_loopback_bind(self):
        with pytest.raises(SystemExit):
            check_bind_safety("0.0.0.0", api_key="")
        check_bind_safety("127.0.0.1", api_key="")


class TestTokensAuthenticate:
    def test_each_principal_is_named(self, tmp_path):
        client = _client(tokens=read_tokens(_token_dir(tmp_path)))
        for name, secret in TOKENS.items():
            resp = _get(client, secret)
            assert resp.status_code == 200
            assert resp.json()["principal"] == name

    def test_tokens_alone_close_the_open_api(self, tmp_path):
        client = _client(tokens=read_tokens(_token_dir(tmp_path)))
        assert _get(client).status_code == 401
        assert _get(client, "wrong").status_code == 401
        assert client.get("/health").status_code == 200

    def test_the_shared_key_and_a_token_are_both_accepted(self, tmp_path):
        client = _client(api_key=KEY, tokens=read_tokens(_token_dir(tmp_path)))
        assert _get(client, KEY).json()["principal"] == SHARED_KEY_PRINCIPAL
        assert _get(client, "d-secret").json()["principal"] == "doctor"
        assert _get(client, "wrong").status_code == 401

    def test_one_principal_token_does_not_admit_another_name(self, tmp_path):
        """Every token is its own secret: knowing one is not knowing the store."""
        client = _client(tokens=read_tokens(_token_dir(tmp_path)))
        assert _get(client, "g-secret").json()["principal"] == "gateway"
        assert _get(client, "g-secretx").status_code == 401

    def test_tokens_satisfy_require_auth(self, tmp_path):
        client = _client(
            tokens=read_tokens(_token_dir(tmp_path)), require_auth=True
        )
        assert _get(client, "g-secret").status_code == 200
        resp = _get(client)
        assert resp.status_code == 401
        assert "missing" in resp.json()["detail"].lower()

    def test_bind_safety_accepts_a_token_store(self, tmp_path):
        check_bind_safety(
            "0.0.0.0", api_key="", tokens=read_tokens(_token_dir(tmp_path))
        )


class TestCreateAppWiring:
    def test_tokens_reach_the_middleware_and_are_on_app_state(self, tmp_path):
        from unittest.mock import MagicMock

        from openjarvis.core.config import JarvisConfig
        from openjarvis.server.app import create_app

        engine = MagicMock()
        engine.engine_id = "mock"
        engine.health.return_value = True
        engine.list_models.return_value = ["test-model"]
        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False

        tokens = read_tokens(_token_dir(tmp_path))
        app = create_app(engine, "test-model", config=cfg, tokens=tokens)
        assert app.state.tokens == TOKENS
        client = TestClient(app)
        assert client.get("/v1/models").status_code == 401
        assert (
            client.get(
                "/v1/models", headers={"Authorization": "Bearer s-secret"}
            ).status_code
            == 200
        )
