"""Test-only server entry with noisy tools. Run by path; nothing in src imports it and no
Settings value can enable these tools."""

import logging
import os
import subprocess

from pydantic import BaseModel

from feedhelm_mcp.app import run_serve
from feedhelm_mcp.redact.logging import setup_logging
from feedhelm_mcp.redact.redactor import Redactor
from feedhelm_mcp.tools.descriptions import describe
from feedhelm_mcp.tools.spec import ToolSpec


class Done(BaseModel):
    ok: bool


_log = logging.getLogger("noisy")


async def boom() -> Done:
    # The tool wrapper already scrubs what the SDK sees. Logging the raw token with a traceback
    # here makes stderr depend on the redacting log formatter, which is what the test proves.
    token = os.environ.get("FEEDHELM_ACCESS_TOKEN", "")
    try:
        raise ValueError(f"upstream said {token}")
    except ValueError:
        _log.exception("tool failed with %s", token)
        raise


async def child_echo() -> Done:
    subprocess.run(["echo", "child-output"], check=True)  # noqa: ASYNC221 - blocking on purpose
    return Done(ok=True)


async def buffered_print() -> Done:
    print("stray-line")
    return Done(ok=True)


def main() -> int:
    redactor = Redactor()
    setup_logging(redactor)
    specs = [
        ToolSpec(name=name, title=name, description=describe("test only"), fn=fn)
        for name, fn in (("boom", boom), ("child_echo", child_echo), ("buffered_print", buffered_print))
    ]
    return run_serve(redactor, extra_specs=specs)


if __name__ == "__main__":
    raise SystemExit(main())
