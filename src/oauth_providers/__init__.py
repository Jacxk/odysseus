"""Register OAuth model providers."""

from src.oauth_providers.codex.provider import provider as codex_provider
from src.oauth_providers.codex import transport as codex_transport
from src.oauth_providers.copilot.provider import provider as copilot_provider
from src.oauth_providers.registry import register

register(codex_provider, codex_transport)
register(copilot_provider)
