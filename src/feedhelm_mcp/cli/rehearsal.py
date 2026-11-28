"""`credentials rehearse`: a practice run of the blind clipboard hand-off with a FAKE token.

Nothing is saved and the keychain is never touched. The command only checks that the clipboard holds
the fake marker (never printed back) and clears it, so the assistant can practise "Copy, then run the
command, without reading the screen" before it meets a real secret.
"""

import argparse
import tempfile
from pathlib import Path
from typing import Final

from feedhelm_mcp.cli import credentials
from feedhelm_mcp.cli.clipboard import ClipboardUnavailable, clear_clipboard, read_clipboard
from feedhelm_mcp.cli.output import emit
from feedhelm_mcp.cli.verify import EXIT_ERROR
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.i18n.language import resolve_language
from feedhelm_mcp.redact.redactor import Redactor

FAKE_TOKEN: Final = "REHEARSAL-FAKE-TOKEN-NOT-A-SECRET-0000"  # noqa: S105  (a public, obviously fake marker)
PAGE_NAME: Final = "feedhelm-rehearsal.html"
PAGE_HTML: Final = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Rehearsal: fake token</title></head>
<body>
<h1>Rehearsal page</h1>
<p>This page shows a FAKE token. It is not a secret and opens nothing. Use it to practise.</p>
<p><code id="tok">{FAKE_TOKEN}</code> <button id="copy" type="button">Copy</button></p>
<p id="msg"></p>
<script>
document.getElementById("copy").addEventListener("click", function () {{
  var text = document.getElementById("tok").textContent;
  var done = function (ok) {{
    document.getElementById("msg").textContent = ok ? "Copied." : "The browser refused. Click Copy yourself.";
  }};
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(function () {{ done(true); }}, function () {{ done(false); }});
  }} else {{
    var box = document.createElement("textarea");
    box.value = text; document.body.appendChild(box); box.select();
    var ok = false;
    try {{ ok = document.execCommand("copy"); }} catch (e) {{ ok = false; }}
    document.body.removeChild(box); done(ok);
  }}
}});
</script>
</body></html>
"""


def write_page(path: Path | None) -> Path:
    target = path if path is not None else Path(tempfile.gettempdir()) / PAGE_NAME
    target.write_text(PAGE_HTML, encoding="utf-8")
    return target


def cmd_credentials_rehearse(args: argparse.Namespace, redactor: Redactor) -> int:
    lang: Lang = resolve_language(getattr(args, "lang", None) or "auto")
    page = getattr(args, "page", None)
    if page is not None or getattr(args, "write_page", False):
        written = write_page(page)
        emit(t("creds.rehearse.page_written", lang, path=str(written)), redactor)
        return 0
    runner = credentials.make_clipboard_runner()
    platform = credentials.clipboard_platform()
    try:
        raw = read_clipboard(runner, platform)
    except ClipboardUnavailable:
        emit(t("creds.rehearse.unreadable", lang), redactor, err=True)
        return EXIT_ERROR
    if raw.strip() != FAKE_TOKEN:
        emit(t("creds.rehearse.not_fake", lang), redactor, err=True)
        emit(t("creds.clipboard.untouched", lang), redactor, err=True)
        return EXIT_ERROR
    cleared = clear_clipboard(runner, platform)
    emit(t("creds.rehearse.ok", lang), redactor)
    emit(t("creds.clipboard.cleared" if cleared else "creds.clipboard.clear_failed", lang), redactor)
    return 0
