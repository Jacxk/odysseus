import pytest


def test_registry_registers_codex_provider():
    import src.oauth_providers  # noqa: F401  (registers providers)
    from src.oauth_providers import registry

    p = registry.get("codex_oauth")
    assert p.id == "codex_oauth"
    assert p.display_name


def test_registry_registers_copilot_provider():
    import src.oauth_providers  # noqa: F401
    from src.oauth_providers import registry

    manifests = {m.id: m for m in registry.list_providers()}
    assert "copilot_oauth" in manifests
    assert manifests["copilot_oauth"].flow_kind == "device"


def test_registry_unknown_provider_raises():
    import src.oauth_providers  # noqa: F401
    from src.oauth_providers import registry

    with pytest.raises(KeyError):
        registry.get("does_not_exist")
