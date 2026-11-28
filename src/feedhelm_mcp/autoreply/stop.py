"""What a Graph answer means for the whole loop, persisted so the next process agrees.

An account lock writes the halt shared with scheduling, a rate limit sets the timed block, a rejected
token is noted. Anything else only affects the call that failed.
"""

from enum import StrEnum

from feedhelm_mcp.autoreply.deps import AutoreplyDeps
from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.runner import blocks


class Stop(StrEnum):
    HALTED = "halted"
    RATE_LIMITED = "rate_limited"
    TOKEN = "token"  # noqa: S105 - a label, not a secret


def graph_stop(deps: AutoreplyDeps, exc: GraphError) -> Stop | None:
    match exc.kind:
        case ErrorKind.ACCOUNT_LOCKED:
            blocks.halt(deps.sched)
            return Stop.HALTED
        case ErrorKind.RATE_LIMITED:
            minutes = exc.retry_after_minutes
            seconds = None if minutes is None else minutes * 60.0
            blocks.set_block(deps.sched, blocks.BLOCK_RATE_LIMIT, deps.clock(), seconds)
            return Stop.RATE_LIMITED
        case ErrorKind.TOKEN_INVALID | ErrorKind.TOKEN_MISSING:
            blocks.note_token_problem(deps.sched)
            return Stop.TOKEN
        case _:
            return None
