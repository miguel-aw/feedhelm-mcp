"""Names of the small switches kept in the autopilot's own database (no imports, so anyone can use them)."""

from typing import Final

KEY_LAST_POLL_AT: Final = "last_poll_at"
KEY_AI_OPTIN_AT: Final = "ai_optin_at"  # written by the typed-phrase consent of the AI plan
KEY_AI_MODE: Final = "ai_mode"  # "draft" or "send"
