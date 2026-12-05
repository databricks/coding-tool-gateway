"""TLS trust-store selection: ``UG_TLS_TRUST_STORE``, the saved ``tls_trust_store``, the default."""

from __future__ import annotations

import json
import sys
import types

import pytest

import ucode.state as state_mod
from ucode import tls


@pytest.fixture
def fake_truststore(monkeypatch):
    """Record inject/extract calls instead of patching the real ``ssl`` module."""
    calls: list[str] = []
    module = types.ModuleType("truststore")
    module.inject_into_ssl = lambda: calls.append("inject")  # type: ignore[attr-defined]
    module.extract_from_ssl = lambda: calls.append("extract")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "truststore", module)
    return calls


def _write_state(**extra) -> None:
    state_mod.STATE_PATH.write_text(
        json.dumps(
            {
                "state_version": state_mod.STATE_VERSION,
                "current_workspace": None,
                "workspaces": {},
                **extra,
            }
        ),
        encoding="utf-8",
    )


class TestResolveTrustStore:
    def test_defaults_to_os(self):
        assert tls.DEFAULT_TRUST_STORE == "os"
        assert tls.resolve_trust_store() == "os"

    @pytest.mark.parametrize("saved", ["os", "python"])
    def test_saved_choice_is_used(self, saved):
        _write_state(tls_trust_store=saved)
        assert tls.resolve_trust_store() == saved
        assert tls.saved_trust_store() == saved

    def test_unknown_saved_choice_warns_and_uses_default(self, capsys):
        _write_state(tls_trust_store="keychain")
        assert tls.resolve_trust_store() == "os"
        assert tls.saved_trust_store() is None
        assert "tls_trust_store='keychain'" in capsys.readouterr().err

    def test_unreadable_state_uses_default(self):
        state_mod.STATE_PATH.write_text("{not json", encoding="utf-8")
        assert tls.resolve_trust_store() == "os"


class TestApply:
    def test_os_store_reaches_new_ssl_contexts(self):
        """The real dependency: after apply, clients that build a default context get truststore's."""
        import ssl

        import truststore

        try:
            assert tls.apply("os") == "os"
            assert isinstance(ssl.create_default_context(), truststore.SSLContext)
        finally:
            tls.apply("python")
        assert not isinstance(ssl.create_default_context(), truststore.SSLContext)


class TestSavedTrustStore:
    def test_save_keeps_other_state(self):
        _write_state(config_scope="user")
        tls.save_trust_store("os")
        saved = json.loads(state_mod.STATE_PATH.read_text(encoding="utf-8"))
        assert saved["tls_trust_store"] == "os"
        assert saved["config_scope"] == "user"

    def test_save_rejects_unknown_value(self):
        with pytest.raises(ValueError, match="Unknown TLS trust store"):
            tls.save_trust_store("system")

    def test_revert_clears_saved_choice(self):
        tls.save_trust_store("os")
        state_mod.clear_state()
        assert tls.saved_trust_store() is None


class TestCertificateFailureHint:
    def test_only_verification_failures_get_the_hint(self):
        import ssl

        from ucode.databricks import _network_error_reason

        failed = ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] self-signed")
        assert tls.is_certificate_failure(failed)
        assert _network_error_reason(failed).startswith(
            "network error: certificate verification failed: [SSL: CERTIFICATE_VERIFY_FAILED]"
        )
        bare = ssl.SSLCertVerificationError("certificate is not trusted")
        assert _network_error_reason(bare).startswith(
            "network error: certificate verification failed: certificate is not trusted. ug "
        )
        assert "UG_TLS_TRUST_STORE" in _network_error_reason(failed)
        assert _network_error_reason("Connection refused") == "network error: Connection refused"


class TestProcessEntryPoints:
    """Every process that makes requests applies the trust store before its work."""

    def test_mcp_proxy_backend_inherits_the_env_var(self):
        from ucode.mcp_proxy_runtime import _RUNTIME_ENV_KEYS

        assert tls.TRUST_STORE_ENV_VAR in _RUNTIME_ENV_KEYS
