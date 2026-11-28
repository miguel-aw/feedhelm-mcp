# Connect to Claude

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

The server speaks MCP over stdio, so any MCP app can launch it. This page covers **Claude Code** and **Claude Desktop**. Do the guided setup first (`feedhelm setup`), so the server can find your credentials.

## Why the snippets use --from

**Why `--from`?** The command (`feedhelm`) and the package (`feedhelm-mcp`) have different names, so never run `uvx` with only the name `feedhelm`: it asks PyPI for a package called `feedhelm`, which is not this project and could be someone else's code. This project's package name is `feedhelm-mcp`. It is not on PyPI yet, so until it is, replace `feedhelm-mcp` in the snippets below with the path of a wheel you built yourself (see the [install guide](install.md)):

```bash
uv build --wheel
```

The wheel appears in `dist/`, for example `/ABSOLUTE/PATH/TO/dist/feedhelm_mcp-0.1.0-py3-none-any.whl`.

**Why `--with keyring`?** `uvx` runs the server in an isolated environment without the `keyring` package, so a token saved in your system keychain would be invisible ("No access token is saved yet"). Keep `--with keyring` in the command (or use the `keyring` extra).

## Find your uvx

Claude apps do not use your terminal's PATH, so give the full path. On macOS or Linux run `which uvx`; on Windows run `where uvx`. Below, `/ABSOLUTE/PATH/TO/uvx` stands for that answer.

## Claude Code

```bash
claude mcp add --scope user --transport stdio feedhelm -- /ABSOLUTE/PATH/TO/uvx --with keyring --from feedhelm-mcp feedhelm serve
```

User scope keeps the setting on your machine, outside any project folder you might share.

## Claude Desktop

Open the config file (create it if it does not exist), add the block, save, then fully quit and reopen Claude Desktop:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "feedhelm": {
      "command": "/ABSOLUTE/PATH/TO/uvx",
      "args": ["--with", "keyring", "--from", "feedhelm-mcp", "feedhelm", "serve"]
    }
  }
}
```

If the server does not show up, look at the Claude Desktop logs (macOS: `~/Library/Logs/Claude/`, Windows: `%APPDATA%\Claude\logs`). The guided setup (`feedhelm setup`) can write this entry for you, with a safety copy of your old file.

## Keep secrets out of these files

**Never put your access token or app secret in a Claude config.** Those files can be read by other programs, and the assistant must never see your token. The server reads the token itself from your keychain or private `.env` file, saved with `feedhelm credentials set token`. After you replace the token, quit and reopen the Claude app so the server restarts.

## Language

Claude Desktop starts the server without your terminal's language settings. To get messages in Brazilian Portuguese, either set `language = "pt-BR"` in `config.toml`, or add this non-secret entry next to `args`:

```json
{
  "env": { "FEEDHELM_LANGUAGE": "pt-BR" }
}
```

## Next step

Ask your assistant something harmless first, like "show my Instagram account". Tools that change your account stay off until you turn them on during setup.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
