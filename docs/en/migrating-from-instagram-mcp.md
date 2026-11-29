# Moving an existing install to the feedhelm names

This tool used to be called `instagram-mcp`. Before the first public release it was renamed to **feedhelm**, to stay clear of the Instagram trademark. If you installed an early copy under the old names, this page shows how to move it by hand. Nothing here is automatic: the new version does not read the old folders, the old keychain entry or the old helper.

If you never installed the old version, you do not need this page.

## The old and new names

| What | Old | New |
|---|---|---|
| Package (wheel) | `instagram_graph_mcp-0.1.0-py3-none-any.whl` | `feedhelm_mcp-0.1.0-py3-none-any.whl` |
| Command | `instagram-mcp` | `feedhelm` |
| Settings folder | `~/.config/instagram-mcp` | `~/.config/feedhelm` |
| Data folder (logs, audit, queue) | `~/.local/state/instagram-mcp` | `~/.local/state/feedhelm` |
| Setting names in `.env` | `INSTAGRAM_MCP_*` | `FEEDHELM_*` |
| Keychain service | `instagram-mcp` | `feedhelm` |
| macOS helper (LaunchAgent) | `local.instagram-mcp.runner` | `local.feedhelm.runner` |
| Name of the server in Claude | `instagram` | `feedhelm` |
| Assistant guide (skill) | `instagram-connect` | `feedhelm-connect` |

The Meta permission names (`instagram_manage_comments` and so on) and your `ig_user_id` setting did not change.

## Steps

Do them in this order. Close Claude first.

1. **Stop the old helper (only if you installed it).** Run `instagram-mcp runner uninstall` with the old version, or, if it is already gone, in Terminal:
   `launchctl bootout gui/$(id -u)/local.instagram-mcp.runner` and then delete `~/Library/LaunchAgents/local.instagram-mcp.runner.plist`.
2. **Install the new version** from PyPI (or from a wheel you build yourself), as in the [install guide](install.md). It gives you the `feedhelm` command.
3. **Move the folders.** In Terminal:
   `mv ~/.config/instagram-mcp ~/.config/feedhelm`
   `mv ~/.local/state/instagram-mcp ~/.local/state/feedhelm`
   If you set `XDG_CONFIG_HOME` or `XDG_STATE_HOME`, move the `instagram-mcp` folder inside those instead.
4. **Rename the settings.** Open `~/.config/feedhelm/.env` and change every `INSTAGRAM_MCP_` at the start of a name to `FEEDHELM_`. Do not paste secrets anywhere else while you do it. The `config.toml` file keeps working as it is.
5. **Move the secrets in the keychain.** The keychain entry is tied to the old service name, so save the values again under the new one: run `feedhelm credentials set token` (and `app_secret` and any `s3_*` value you used). Paste each value into the hidden prompt, or use `--from-clipboard`. After `feedhelm verify` works, delete the old entries from the Keychain Access app (search for `instagram-mcp`) or with `security delete-generic-password -s instagram-mcp -a access_token`. Never print a secret with `security ... -w`.
6. **Reinstall the helper** (only if you used scheduling): `feedhelm runner install`.
7. **Change the entry in Claude.** Remove the old `instagram` server (`claude mcp remove instagram --scope user`, or delete the `instagram` block in Claude Desktop's config file) and add the new one from the [Claude configuration guide](claude-config.md), named `feedhelm`.
8. **Reinstall the assistant guide**, if you used it: delete `~/.claude/skills/instagram-connect` and run `feedhelm setup` again.
9. **Check.** Run `feedhelm doctor`, then ask Claude: "Check my Instagram connection".

If something does not work, `feedhelm doctor` says what is missing. The old audit log and scheduled queue are kept by step 3, because the whole folder moves.
