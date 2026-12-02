from __future__ import annotations

from config.settings import get_settings
from app.core.security.jwt import create_email_unsubscribe_token


def email_preference_links(user_id: str) -> tuple[str, str]:
    """Return configured preferences and scoped unsubscribe confirmation URLs."""
    app_url = (get_settings().public_app_url or "").strip().rstrip("/")
    if not app_url.startswith(("https://", "http://")):
        raise ValueError("PUBLIC_APP_URL must be an absolute HTTP(S) URL for email links")
    token = create_email_unsubscribe_token(user_id)
    return (
        f"{app_url}/unsubscribe?token={token}",
        f"{app_url}/preferences?tab=alerts",
    )
