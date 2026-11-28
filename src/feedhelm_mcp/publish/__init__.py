"""Publishing core: pure modules (limits, validation, step machine) plus thin I/O shells.

Layering rule: nothing in this package imports tools/, cli/, i18n/ or the MCP SDK. Core code
carries catalog KEYS only; the tool layer turns them into words.
"""
