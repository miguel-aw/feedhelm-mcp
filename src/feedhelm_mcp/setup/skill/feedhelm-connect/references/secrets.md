# Saving the credentials (the model never sees them)

The access token and the app secret are secrets. You never read them from the screen, never ask for them in chat, never repeat them. The person saves them with a command that has a hidden prompt.

## The generate and reveal screens are the person's

- The "Generate token" consent popup is done by the person. Do not read the token off the screen.
- The App secret is revealed by the person (the page asks for their password). Do not read it off the screen either.
- Preferred token: a System User token (Unified login). It never expires, so setup will not break in two months. A short-lived token is worse: it expires and the connection fails later.

## Blind credential handoff (the secret never enters your context)

A model cannot "forget" something it has seen. So the design is that you never hold the secret: it goes from the page to the clipboard to the keychain, and the clipboard is cleared right after. Be honest about the limit: you cannot guarantee that a given browser tool will not attach page content to its answer. That is why there is a rehearsal first, and why any secret that ever reaches the conversation is treated as burned.

Default flow (route B, the person copies):
1. While a secret may be visible on screen (the token popup, the app secret field after Show), do NOT call screenshot, zoom, find, read_page, get_page_text or any other tool that returns page content. Just wait.
2. Say: "I will wait. When the token appears, click Copy yourself, then tell me 'copiei'. I will save it to your keychain without looking at it."
3. When the person says it is copied, run `feedhelm credentials set token --from-clipboard` (or `app-secret --from-clipboard`) and read only its masked output. If you cannot run commands, ask the person to run it in their own terminal.
4. The command checks that the clipboard holds something that looks like a credential, saves it (system keychain, or a private `.env` file when no keychain exists), and clears the clipboard. It prints "Saved to the system keychain. The clipboard was cleared." and never the value.
5. Only after the command succeeded and the popup is closed may you look at the screen again.
6. If the command refuses (not readable, looks like a command or link, too short or long), nothing was saved and the clipboard was left alone: tell the person plainly and ask them to copy again, or use the hidden prompt. Never loop.
7. The app secret needs the person's own password to reveal. The person types it; you never do.
8. If a secret ever appears in the conversation (a screenshot, a page read, chat), stop. Tell the person to rotate it (revoke it: generate a new token, or reset the app secret in the dashboard) and treat the old one as burned.

Other routes:
- Route A (optional shortcut, UNVERIFIED, off by default): you click the page's Copy button without reading the screen. It may not work because browsers can refuse a clipboard write from a click that is not made by a human. If the command then reports an empty or implausible clipboard, go back to route B. Never retry in a loop.
- Route C (only an idea, NOT built, UNVERIFIED): an in-page script posting the value to a one-shot loopback receiver. Pages usually block this with their content security policy. Do not attempt it.

## Rehearsal with a fake token (recommended before the first real use)

1. Run `feedhelm credentials rehearse --write-page`. It writes a tiny local web page and prints where it is. The page shows an obviously FAKE token and a Copy button.
2. Open that page in a NEW tab, say you will wait, and ask the person to click Copy and tell you "copiei".
3. Run `feedhelm credentials rehearse`. It only checks that the clipboard holds the fake token, clears the clipboard and saves nothing (the keychain is not touched).
4. Ask the person to confirm that the fake token never appeared in this conversation (no screenshot, no page text). Only if they confirm, use the real screens. If the fake value did appear, do not use the real screens with this setup: tell the person plainly.

Sentence to use:
- pt-BR: "Vou esperar. Quando a chave aparecer, clique em Copiar você mesmo(a) e me diga 'copiei'. Eu salvo no seu chaveiro sem olhar a tela."
- EN: "I will wait. When the token appears, click Copy yourself, then tell me 'copied'. I will save it to your keychain without looking at it."

## Steps for the person (typing at the hidden prompt, the default) (say these in the person's language)

1. Open a normal terminal window yourself (not this chat window).
2. Run: `feedhelm credentials set token`
3. At the hidden prompt, paste the token and press Enter. Nothing is shown while pasting; that is expected.
4. Run: `feedhelm credentials set app-secret` and do the same with the app secret.
5. Alternative: copy the value, then run the same command with `--from-clipboard`. Nothing is shown and the clipboard is cleared after saving.
6. Run `feedhelm verify`, then `feedhelm doctor`. Or run `feedhelm setup` to finish everything in one go.

Sentence to use:
- pt-BR: "Agora abra o Terminal (uma janela normal, fora desta conversa) e rode: feedhelm credentials set token. Cole a chave no campo escondido e aperte Enter. Depois faça o mesmo com: feedhelm credentials set app-secret."
- EN: "Now open a normal terminal window (outside this chat) and run: feedhelm credentials set token. Paste the token at the hidden prompt and press Enter. Then do the same with: feedhelm credentials set app-secret."

## If a secret shows up in the chat

Refuse to receive it. Do not use it, do not repeat it. Tell the person to treat it as exposed: rotate it in the Meta dashboard (a new token, or reset the app secret), and then save the new one with the hidden prompt or the `--from-clipboard` command.

## Values that are NOT secret (you may collect them)

- App id (App settings, Basic)
- Instagram user id (digits only)
- The Instagram handle

## What the final checks mean

- `/me` returns an empty list on this path. That is normal; it is not an error.
- The check goes to the Instagram user id, not to `/me`. If it prints the handle and a media count, the connection works.
- A System User token reports that it never expires.
- Only read access is turned on. Publishing, comments and messages stay off until the person turns them on.
