"""OAuth auth_status refresh behavior."""

from unittest.mock import MagicMock, patch

import src.oauth_providers  # noqa: F401
from src.oauth.service import auth_status


def test_auth_status_refreshes_expired_access_token():
    ep = MagicMock()
    ep.id = "ep-copilot"
    ep.auth_type = "copilot_oauth"

    expired_tokens = {
        "access": "old-copilot",
        "refresh": "gho_refresh",
        "expires": 1,
    }
    fresh_tokens = {
        "access": "new-copilot",
        "refresh": "gho_refresh",
        "expires": 9_999_999_999_999,
    }

    with patch("src.oauth.service.load_tokens", side_effect=[expired_tokens, fresh_tokens]):
        with patch("src.oauth.service.ensure_valid_tokens", return_value=fresh_tokens) as refresh:
            status = auth_status(ep)

    refresh.assert_called_once_with("ep-copilot")
    assert status == "connected"
