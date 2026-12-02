# Meta, Instagram and Facebook setup, step by step

Placeholders used below: `<ig_handle>`, `<page_name>`, `<portfolio_name>`, `<app_id>`, `<ig_user_id>`. Replace them with what the person tells you; never invent values.

Read this first: screen names and button labels at Meta, Instagram and Facebook drift often. These click paths were reconstructed from notes and are pending live re-verification in a real browser. Labels change; if a screen differs from the text, describe what you see to the person, say that the guide may be out of date, and ask before going on. Trust the screen over the text.

Pacing rule for every creating action (account, Page, portfolio, app, role, token): ask for an explicit yes naming the action, do it once, take a screenshot, look for an "unusual activity" notice, then pause. Offer to continue in a later sitting after the big steps. Never retry a creating action quickly. Never say or promise a time to wait; just say "wait" or "take a break".

ONE app per person. If app creation seems to fail, stop and look at the account's Apps list before doing anything else.

## Step 0: Preflight

Use `references/chrome-setup.md`. Browser tools connected, new tabs opened, the person logs in to instagram.com, facebook.com and developers.facebook.com themselves.

Gate: WAIT for the person to log in, enter any 2FA code and solve any CAPTCHA. You never type or read them.

## Step 1: Is the Instagram account professional?

Confirm the handle (`<ig_handle>`) with the person. Open the account's Settings and look for the account type (Settings, then "Account type and tools" or similar).

- Business or Creator: good, go on.
- Personal: explain that switching to a professional account (Business or Creator) is free and reversible; the person can switch back. Get an explicit yes. Let the person click and confirm each screen; you guide, you do not accept terms for them.

Sentence to use:
- pt-BR: "Sua conta parece ser pessoal. Para usar esta ferramenta ela precisa ser profissional (Criador ou Empresa). É grátis e dá para voltar atrás. Posso te guiar nessa mudança? Responda sim ou não."
- EN: "Your account looks personal. This tool needs a professional account (Creator or Business). It is free and you can switch back. May I guide you through the change? Answer yes or no."

Gate: explicit yes, then WAIT while the person confirms each screen.

## Step 2: Facebook Page

Whether a Page is required depends on the login path the app offers (the older Facebook Login path links the Instagram account to a Page; the newer Unified login may not). Pending live re-verification: ask the person what the app creation screen offers and explain the consequence in plain words.

If a Page is needed and none exists, create one only after an explicit yes. Ask the person for the `<page_name>`, the category and a short description. Never invent them. Create it once, take a screenshot, pause.

Gate: explicit yes for the creation, WAIT if Facebook asks for a code or CAPTCHA.

## Step 3: Meta developer account

Open developers.facebook.com. If this is the person's first time, Meta asks them to register as a developer and to verify a phone number or email.

Gate: WAIT while the person completes the verification and accepts the terms themselves. Do not click "accept" for them.

## Step 4: Business portfolio

Unified login needs a Business portfolio. It is free and can stay unverified ("verify later"). Business Settings is a screen you NEVER operate (see the automated browsing section in `SKILL.md`): the person creates the portfolio themselves, once, using the `<portfolio_name>` and contact details they choose. You only describe where to click and read the result back. Pause afterwards.

Gate: the person says the portfolio was created; then pause before the next step.

## Step 5: Create the Meta app

Create ONE app, only one app per person. Choose the use case about managing messaging and content on Instagram (the wording is drift-prone, so match it by meaning). Give it a plain name and the person's contact email, supplied by the person.

Gate: explicit yes, do it once, screenshot, then a real pause. Look for an "unusual activity" notice. If one appears, stop and open `references/troubleshooting.md`.

## Step 6: Login configuration and the token type

Preferred path: a System User token (Unified login). A System User token never expires, so the connection does not break in two months. A short-lived token is worse: it expires and a later check fails.

Permissions to ask for, mapped to what `feedhelm doctor` reports:
- Reading: `instagram_basic` (enough for the first, read-only connection).
- Comments, insights, publishing or messages: ask for the matching permission only if the person decides to enable that capability later. Do not request them now.

The person generates the token themselves (Step 8). You only prepare the configuration, one change at a time, with their yes.

Lessons from a live session on 2026-11-21 (seen once; screens change, so trust the screen):
- System users, adding an app to a portfolio and every other Business Settings screen are done by the person, never by you; you only describe the clicks.
- To create a System User, the app MUST belong to the same Business portfolio. Otherwise the Add button is disabled with a tooltip that says an app must be part of this portfolio. Adding an app to a portfolio is hard to reverse, so ask the person first and wait for an explicit yes.
- The "Generate token" button yields a FIXED permission set (observed 2026-11-27: no `instagram_manage_insights`, no `instagram_manage_contents`); regenerating does not add permissions added later, and Meta refuses media delete without `instagram_manage_contents` (Graph code 10). How to choose permissions is UNVERIFIED (a System User token in the portfolio that OWNS the app; adding an app to a portfolio is hard to reverse, so ask the person first). Deleting in the Instagram app is the manual fallback.
- The "Generate token" button on the app's Instagram setup page did NOT put a newly added permission (`instagram_manage_insights`) into the new token, even after 4 regenerations. To choose the permissions, a System User in the portfolio that owns the app may work (UNVERIFIED, not tried).
- Do NOT regenerate tokens over and over: bursty activity can trigger the code 200 / subcode 5258005 pause (see `references/troubleshooting.md`). One generation, check, then stop and ask.
- With Unified login, the dashboard lists both `instagram_*` and `instagram_business_*` variants of the permission names (seen once, not fully verified).
- Pages can look greyed out or disabled while loading. Wait, look again, and do not click blindly.

Gate: explicit yes for each setting that grants a permission.

## Step 7: Instagram Tester role

In the app's roles, add `<ig_handle>` as an Instagram Tester. The person must accept the invitation inside Instagram (Settings, then "Apps and websites", then "Tester invites"). Accepting is their decision and needs their explicit yes first.

Gate: WAIT while the person opens Instagram and accepts the invite.

## Step 8: Token, app id and Instagram user id

The person clicks Generate token and finishes the consent popup. You never read the token off the screen, and you take no screenshot and read no page while the popup shows: use the blind hand-off in `references/secrets.md` (the person clicks Copy, then you run `--from-clipboard`; rehearse with the fake token first). The person also reveals the App secret with their own password; you never read it either, and the same blind hand-off applies.

You may collect these NON-secret values from the page and from the person: `<app_id>` (App settings, Basic) and `<ig_user_id>` (digits only). Confirm the user id by asking the person to read it back; verification later checks that it returns the expected handle.

Gate: WAIT for the Generate token popup and for the App secret reveal to be completed by the person.

## Step 9: Hand-off to the terminal

Follow `references/secrets.md`: either the blind clipboard hand-off, or the person opens a normal terminal and runs `feedhelm credentials set token` and `feedhelm credentials set app-secret`, then `feedhelm verify` and `feedhelm doctor`, or `feedhelm setup` to finish.

Gate: WAIT for the person to say the commands ran. You only see the plain-language result.

## Step 10: What the person has now

Say plainly:
- The app stays in development mode. That is enough for the person's own account.
- App Review is only needed to serve other people's accounts. It is not part of this setup.
- Only read access is on. Publishing, comments and messages stay off until the person turns them on.
- Some features (publishing Reels, comments, messages, scheduling) are experimental and not yet verified on live accounts.

Gate: none, read-only summary.
