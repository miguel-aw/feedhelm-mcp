# Install feedhelm

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

This page gets the tool onto your computer. It takes about ten minutes. You do not need to know how to code, but you will type a few commands into a terminal window (on a Mac: the app called Terminal).

**Status:** the package is on PyPI as `feedhelm-mcp` (first release 2026-11-28), so you can run it with a single `uvx` line once uv is installed. You can also install it as a permanent command, or build it yourself from a copy of the source code or from a wheel file (a single installable file). All ways are below.

## Requirements

- A Mac, Windows or Linux computer. Scheduled posts (the background helper) are only set up for macOS so far.
- Python 3.12 or newer. You do not install it by hand: the tool called uv takes care of it.
- An Instagram professional account (Business or Creator) linked to a Facebook Page. If you do not have these yet, the [Meta setup guide](setup-guide.md) walks you through it.

## Install uv

uv is a small program that installs and runs Python tools. Follow the official instructions for your system: [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/). Then close and reopen your terminal and check it:

```bash
uv --version
```

## Install feedhelm

Pick one way.

**Way 1: from PyPI (recommended).** Nothing to download by hand. Either run it on demand with `uvx`, or install the `feedhelm` command once:

```bash
uvx --with keyring --from feedhelm-mcp feedhelm setup
uv tool install --with keyring feedhelm-mcp
```

Files from your computer (`publish_image_file`, `publish_carousel_file`, `publish_reel_file`, `publish_story_file`) also need the optional upload add-on and your own storage bucket. For that, replace `feedhelm-mcp` with `'feedhelm-mcp[s3]'` in the commands above (for example `uvx --with keyring --from 'feedhelm-mcp[s3]' feedhelm serve`). If you only publish from public links, the plain form is enough, and `feedhelm doctor` tells you when the add-on is missing. The guided setup can create that bucket with you; see [media storage](media-storage.md) (optional, may cost money above the free tier).

**Way 2: from a copy of the source code.** Download or clone the project to a folder, then install it from that folder. `/ABSOLUTE/PATH/TO/feedhelm-mcp` stands for the full path of the folder.

```bash
uv tool install /ABSOLUTE/PATH/TO/feedhelm-mcp
```

**Way 3: from a wheel.** Inside the project folder, build the wheel, then install the file it creates in the `dist` folder.

```bash
uv build --wheel
uv tool install /ABSOLUTE/PATH/TO/dist/feedhelm_mcp-0.1.1-py3-none-any.whl
```

Ways 1 (the `uv tool install` line), 2 and 3 install a command called `feedhelm`. The name of the package is `feedhelm-mcp`; the bare name `feedhelm` is not this project's package, so never install by that name.

## Check it works

```bash
feedhelm version
```

You should see a version number. If the terminal says the command was not found, close and reopen the terminal, or run `uv tool update-shell` and open a new terminal.

## Next step

Run the guided setup. It talks to you in plain language, asks before it changes anything and never asks you to type a secret into a chat:

```bash
feedhelm setup
```

Then connect your assistant by following [Connect to Claude](claude-config.md). If something fails, the last words of the error usually say what to do; the tool also has `feedhelm doctor`, a checkup that explains problems in plain words.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
