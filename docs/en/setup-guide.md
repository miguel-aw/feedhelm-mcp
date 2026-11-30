# Set up Meta by hand

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

This guide is for people who prefer to do the Meta side themselves, or whose guided setup (`feedhelm setup`, with the `feedhelm-connect` guide for Claude in Chrome) cannot be used. Nothing here needs code. You will click through screens at Instagram, Facebook and Meta for Developers, and then save two secrets with a command in your own terminal.

Be honest with yourself about one thing: Meta changes its screens and button names often. This guide describes what to look for by meaning. If a screen looks different, trust the screen, not this text.

## Before you start

You need about an hour and a calm moment. Have your phone nearby for security codes. Install the tool first with the [install guide](install.md).

Placeholders used below: `<ig_handle>` is your Instagram username, `<page_name>` your Facebook Page name, `<business_portfolio>` the name of your Business portfolio and `<app_id>` the number Meta gives your app.

## Make sure your Instagram account is professional

Open Instagram, go to Settings and look at the account type. It must be **Business** or **Creator**. A personal account does not work. Switching is free and you can switch back. Follow the steps Instagram shows and accept its terms yourself.

## Facebook Page

Depending on the login type you choose later, the Instagram account may need to be linked to a Facebook Page. If you do not have a Page, create one from your Facebook account: choose a name, a category and a short description, then link it to your Instagram account in the Page settings. Create the Page once and do not repeat it.

## Developer account

Go to the Meta for Developers site (developers.facebook.com) and sign in with your Facebook account. The first time, Meta asks you to register as a developer and to confirm a phone number or an email. You type the codes and accept the terms yourself.

## Business portfolio

The newer login type needs a Business portfolio (a free container for your business assets). Create one in Meta Business settings with the name `<business_portfolio>`. You can leave it unverified ("verify later"). Create it once.

## Create the app

In Meta for Developers, create **one** app. Pick the use case about managing messaging and content on Instagram (the wording changes; match it by meaning). Give it a plain name and your contact email. One app per person is enough. If creation seems to fail, look at your Apps list before trying again: creating several apps quickly is exactly what upsets Meta.

## Login type and System User token

Two login paths exist. The one with a **System User token** is preferred: that kind of token does not expire, so the connection does not break two months later. A short-lived token also works for a first test but stops working after a while.

In the app, open the Instagram product and its login settings, and in your Business settings create a System User, give it your app and your Instagram account, then choose **Generate token**. You click through the consent screen yourself. Do not copy the token anywhere except the hidden prompt in the step "Save the secrets".

### Lessons from a live session (2026-11-21)

These were seen once; Meta's screens change, so trust what you see. Anything marked UNVERIFIED was not tried.

- To create a System User, the app must belong to the **same Business portfolio**. If it does not, the Add button is disabled, with a tooltip saying an app must be part of the portfolio. Adding an app to a portfolio is hard to reverse, so decide that on purpose, and an assistant must ask you first.
- The **Generate token** button gives a FIXED permission set (observed 2026-11-27: no `instagram_manage_insights`, no `instagram_manage_contents`); regenerating does not add permissions added later, and deleting posts is refused by Meta without `instagram_manage_contents`. The way to choose permissions is UNVERIFIED; adding an app to a portfolio is hard to reverse, so ask the person first. Deleting in the Instagram app is the manual fallback.
- The **Generate token** button on the app's Instagram setup page did **not** add a newly added permission (`instagram_manage_insights`) to a new token, even after 4 regenerations. To choose the permissions, a System User in the portfolio that owns the app may work (UNVERIFIED).
- Do not regenerate tokens again and again: bursts of activity can trigger the code `200` / `5258005` pause (see the troubleshooting guide).
- The Claude in Chrome extension can disconnect in the middle of a session. The guide then falls back to plain manual steps: it tells you what to click and you click.
- A page can look greyed out or disabled while it is still loading. Wait, look again, and do not click blindly.
- With Unified login, the permission names in the dashboard include both `instagram_*` and `instagram_business_*` variants (not fully verified).

## Permissions per capability

Ask for only the permissions for what you will turn on. Names below are the Facebook Login names; the Instagram Login path adds the word "business" (for example `instagram_business_basic`).

- Read your account, posts and comments: `instagram_basic`
- Insights (numbers about reach and engagement): `instagram_manage_insights`
- Publish photos, carousels and Reels: `instagram_content_publish`
- Reply to, hide or delete comments: `instagram_manage_comments`
- Read and answer direct messages: `instagram_manage_messages`

Start with `instagram_basic` alone. Add the others later, only when you enable that capability in the setup. Deleting a post uses another permission and may not work on every login path; it has not been tried live.

## Add yourself as Instagram Tester

While your app is in development mode, it only works for accounts that have a role on your app. In the app's roles, add your Instagram account `<ig_handle>` as an **Instagram Tester**. Then open Instagram (Settings, then Apps and websites, then Tester invites) and accept the invitation yourself.

## Save the secrets

Your access token and your app secret are secrets. **Never paste them into a chat, an email or a Claude config file.** Open a normal terminal window (not a chat) and run these two commands. Each one shows a hidden prompt: paste the value and press Enter. Nothing appears while you paste; that is normal.

```bash
feedhelm credentials set token
feedhelm credentials set app-secret
```

### Alternative: copy instead of typing

You can also **copy** the value on the Meta page yourself (click the page's Copy button) and then run the same command with `--from-clipboard`:

```bash
feedhelm credentials set token --from-clipboard
feedhelm credentials set app-secret --from-clipboard
```

The command reads your clipboard without showing it, checks that it looks like a credential (and not, for example, a command you copied by mistake), saves it to your system keychain (or a private `.env` file) and then **clears the clipboard**. It prints "Saved to the system keychain. The clipboard was cleared." and never the value. If the clipboard cannot be read or the value looks wrong, nothing is saved and the clipboard is left alone. The hidden prompt above stays the default.

### Letting the assistant help without seeing the secret

A model cannot "forget" something it has seen, so the design is that the assistant never holds the secret. While a token or app secret is on screen, the assistant waits and does not look at the page. You click **Copy** yourself and say so (for example "copiei" or "copied"); the assistant then runs the `--from-clipboard` command and reads only its masked answer. The app secret needs your own password to reveal: you type it, never the assistant.

Claude Code may ask you to approve the first write tool call; that prompt is separate from this MCP and is yours to answer.

Practise first with a fake token: `feedhelm credentials rehearse --write-page` writes a small local page with an obviously fake token and a Copy button. Open it, click Copy, say so, and the assistant runs `feedhelm credentials rehearse` (it saves nothing and clears the clipboard). Then confirm that the fake value never appeared in the conversation. Only then use the real screens.

Honest limit: nobody can guarantee that a given browser tool will not attach page content to what the assistant receives. That is why the rehearsal exists, and why a secret that ever reaches the conversation is treated as burned: create a new token or reset the app secret, and save the new one. Two other ideas exist and are not part of the default: the assistant clicking Copy for you (it may not work, because browsers can refuse a clipboard write from a non-human click; UNVERIFIED), and a page script sending the value to a local receiver (not built, UNVERIFIED, usually blocked by the page).

Then check the connection and get a plain-language checkup:

```bash
feedhelm verify
feedhelm doctor
```

Your `<app_id>` and your Instagram user id are not secret; the setup asks for them when needed.

## Media storage (optional)

To publish from files on your computer you also need a storage bucket of your own, which the guided setup can create with you. It is optional (public links work without it), and it can cost money above Cloudflare's free tier. Read the [media storage guide](media-storage.md) first.

## App Review and development mode

Your app stays in **development mode**. That is enough for your own account. It only works for accounts that have a role (admin, developer or tester) on your own app. Accounts that are not yours, with no role on your app, need **Meta App Review**: Meta must approve the permissions first. App Review is not part of this setup, and you are the one who answers to Meta's rules for your account.

## Go slowly

Do the steps above one at a time and take breaks between the ones that create something (Page, portfolio, app, roles, token). A burst of activity can make Meta pause your developer account: the error shows as code 200 with subcode 5258005. If that happens, stop and follow the [account locked and Confirm account steps](troubleshooting.md#account-locked-confirm-account): open the page Meta points to, choose **Confirm account**, follow its steps and wait a few minutes before trying again. Do not repeat the same action while the pause lasts.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
