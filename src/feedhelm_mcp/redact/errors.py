"""Turn an exception into a bounded, scrubbed one-line message."""

from feedhelm_mcp.redact.redactor import Redactor


def safe_message(exc: BaseException, redactor: Redactor, limit: int = 300) -> str:
    name = type(exc).__name__
    try:
        detail = str(exc)
    except Exception:
        return f"{name}: <unprintable>"
    text = redactor.scrub(f"{name}: {detail}")
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[:limit] + "..."
    return text
