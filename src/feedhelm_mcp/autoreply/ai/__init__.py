"""Tier 3 building blocks: the model port, the safety harness, a fake and a command adapter.

Optional and off by default. Nothing here imports a model SDK or a network module: the model call
lives in the person's own program. Comment text is quoted DATA; the harness limits what can leave.
Tier 3 cannot be made injection-proof, only blast-radius-limited.
"""
