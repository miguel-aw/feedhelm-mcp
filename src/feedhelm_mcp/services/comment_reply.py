"""The one POST that publishes a public reply to a comment, shared by the interactive tool and the
comment autopilot sender so both behave identically."""

from feedhelm_mcp.safety.facade import GraphWriter
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError


async def post_reply(writer: GraphWriter, comment_id: str, text: str, account_key: str) -> str:
    """Send one reply and return its id. An answer without an id is ambiguous: it may have been sent."""
    response = await writer.post(comment_id, "replies", data={"message": text}, account_key=account_key)
    new_id = response.data.get("id")
    if not isinstance(new_id, str | int) or not str(new_id):
        raise AmbiguousWriteError  # sent, but the answer carried no reply id
    return str(new_id)
