"""The only place in the package that prints. Everything is scrubbed first.

This is also the single hook where a future locale layer plugs in (guided setup).
"""

import sys

from feedhelm_mcp.redact.redactor import Redactor


def emit(text: str, redactor: Redactor, *, err: bool = False, end: str = "\n") -> None:
    stream = sys.stderr if err else sys.stdout
    print(redactor.scrub(text), file=stream, flush=True, end=end)
