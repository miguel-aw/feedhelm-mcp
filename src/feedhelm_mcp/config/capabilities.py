"""Write capability names: the single place that owns them.

Guided setup stores the person's choice in `write_capabilities`. The setting gates which
write tools are listed and allowed: a tool whose capability is not chosen never appears.
"""

from typing import Final, Literal

type WriteCapability = Literal["publish", "comments", "messages", "delete", "collaboration"]

# Asked about in guided setup.
SETUP_CAPABILITIES: Final[tuple[WriteCapability, ...]] = ("publish", "comments", "messages", "delete")
# Never asked in guided setup: the person turns these on by hand (setup keeps them if already on).
ADVANCED_CAPABILITIES: Final[tuple[WriteCapability, ...]] = ("collaboration",)
WRITE_CAPABILITIES: Final[tuple[WriteCapability, ...]] = (*SETUP_CAPABILITIES, *ADVANCED_CAPABILITIES)
