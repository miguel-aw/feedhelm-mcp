"""Write capability names: the single place that owns them.

Guided setup stores the person's choice in `write_capabilities`. The setting gates which
write tools are listed and allowed: a tool whose capability is not chosen never appears.
"""

from typing import Final, Literal

WRITE_CAPABILITIES: Final = ("publish", "comments", "messages", "delete")

type WriteCapability = Literal["publish", "comments", "messages", "delete"]
