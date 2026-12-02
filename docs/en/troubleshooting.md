# Troubleshooting

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

When something fails, the tool shows a short message in plain language and what to do. This page explains the same problems in more detail, so you can find yours by its code.

## First steps

Before anything else, run these two commands in your own terminal window. They are safe: they only read.

```bash
feedhelm verify
feedhelm doctor
```

`feedhelm verify` checks your token and your account. `feedhelm doctor` is a full checkup and explains each problem it finds in plain words, with the fix.

## Account locked: Confirm account

If you see code `200` with subcode `5258005`, Meta has paused your developer account because it saw a burst of unusual activity, often while an app, Page or token was being created. It is not a ban, and it usually clears.

1. **Stop everything.** Do not retry the command, and do not create anything else (apps, Pages, tokens) while the pause lasts. Retrying makes it worse.
2. Open the page Meta points to: `developers.facebook.com/r/user/error`.
3. Choose **Confirm account** and follow the steps it shows (typically a code by email, a check that you are a person, and a code by text message). You do these yourself.
4. Wait a few minutes.
5. Then go slowly: one thing at a time, with pauses between steps that create something.

This behavior was reported from real use and is not described in Meta's public documentation, so the screens and the steps may differ a little. If they do, trust what Meta shows you.

## Token problems

- **Token expired or revoked** (code `190`): create a new token and save it with `feedhelm credentials set token`. A System User token does not expire; a short-lived token does.
- **Metrics and delete-post need another way to get a token.** The dashboard "generate token" button gives a fixed set of permissions and does not include permissions added to the app later, so `instagram_manage_insights` and `instagram_manage_contents` do not arrive that way. A System User token is the likely route, and the app must belong to your business portfolio for that. This is not yet verified.
- **"Generate token" gives a FIXED permission set:** observed live (2026-11-27): the token carried ads_management, ads_read, instagram_basic, instagram_manage_comments, instagram_content_publish, instagram_manage_messages and public_profile, but not `instagram_manage_insights` and not `instagram_manage_contents`. Regenerating does not add permissions added to the app later. How to choose the permissions is UNVERIFIED (a System User token in the Business portfolio that OWNS the app; the app must belong to that portfolio, and adding an app to a portfolio is hard to reverse, so ask the person first). Deleting a post in the Instagram app is the manual fallback.
- **"Generate token" did not include a new permission:** seen live on 2026-11-21: four regenerations after adding `instagram_manage_insights` did not include it. Do not keep regenerating (bursts can trigger the `200` / `5258005` pause). A System User in the portfolio that owns the app may let you choose permissions (UNVERIFIED). To create a System User, the app must belong to the same Business portfolio.
- **A token or secret appeared in a chat or a screenshot:** treat it as burned. Create a new token or reset the app secret, then save the new one with `feedhelm credentials set token --from-clipboard` or at the hidden prompt.
- **The browser connection dropped, or a page looks greyed out:** the guide continues with plain manual steps. Wait for the page to finish loading before clicking.
- **Empty list from `/me`:** on the Instagram login path this is normal, not an error. The tool checks your account through your Instagram user id instead.
- **"Invalid field" about `account_type`:** also expected on this path. The field does not exist there.
- **After you replace a token:** quit and reopen the Claude app so the server restarts.

## Publishing quirks

- **The caption can disappear.** A publish can succeed while Meta quietly drops the caption (the container then reports a `config_issue`, for example `CAPTION_NOT_ATTACHED`). The tool reads the result back after publishing and tells you; if the caption is missing, you cannot edit it afterwards. See [what Meta does not allow after publishing](after-publishing.md).
- **Not ready yet:** a video needs a minute or more to process. Check the status again before publishing.
- **Never publish twice by hand:** if you are unsure whether a post went out, look at your profile first. The tool does not retry a publish on its own, to avoid duplicates.

## Staying on the right side of Meta

If every change is refused with a message saying changes are stopped on purpose, the circuit breaker is on: Meta answered with a block-style error, so the tool stopped everything for a cooling-off time (24 hours by default). It never retries by itself. Reading still works, but the account may be restricted.

1. **Do nothing for now.** Do not retry, do not create an app, portfolio or ad account, and do not generate tokens again and again.
2. Open **Account Status** in the Instagram app and read it.
3. If you want a review, write the request yourself, truthfully. Never let an assistant click "Request review" or write it for you.
4. When the cooling-off time is over and the account looks fine, run `feedhelm resume` in your own terminal. Before the time is over it also needs `--early`; waiting is safer.
5. Then go slowly: one change at a time. The pacing defaults are explained in [Safety and approval](safety.md).

An advertising restriction of a business portfolio is separate from the Instagram account itself, and posting through the API may keep working. A restricted portfolio might also block creating a token with some permissions (not verified). Do not use browser automation on Meta pages while you wait.

## Full error table

Every error the tool recognizes. A `*` in the first column means any code. If your error is not here, the tool shows a general message and the details line; `feedhelm doctor` can help whoever supports you.

| Code | What it means | What to do |
|------|---------------|------------|
| `200 / 5258005` | Meta paused your developer account (unusual activity). | Stop everything and follow the Confirm account steps above. |
| `10` (plain text: "Your app lacks a required permission") | Meta refused the call because the token does not carry a permission (seen live: `instagram_manage_contents` for deleting a post). Not a lock and not retryable. | Run `feedhelm doctor`: it lists, for each write feature you turned on, whether the token has its permission. Add the permission to the app and create a new token (see the note on "Generate token" below), or do it by hand in the Instagram app. |
| `10 / 2534022` | The 24-hour window to answer this person has closed. | Wait for them to write again, then answer. |
| `10 / 2018278` | The 24-hour window to answer this person has closed. | Wait for them to write again, then answer. |
| `10 / 2018065` | The 24-hour window to answer this person has closed. | Wait for them to write again, then answer. |
| `551 / 1545041` | This person cannot receive messages right now. Nothing was sent. | Try again later. |
| `200 / 1545041` | This person cannot receive messages right now. Nothing was sent. | Try again later. |
| `200 / 2534041` | Messages are switched off for apps on this account. | In the Instagram app open Settings, then Connected tools, and turn on access to messages. |
| `10 / 2534077` | Instagram could not confirm the link between your account and your Facebook Page. | Check that link and that two-factor login is on, then try again. |
| `100 / 2534014` | Instagram could not find the person you want to answer. | Open the conversation again and answer from there. |
| `100 / 2534015` | Instagram did not accept the message text. | Check that the text is not empty or too long. |
| `100 / 2534037` | Another app is handling this conversation. | Answer it in that app or in the Instagram app. |
| `100 / 2534029` | Meta blocked the action because of its content rules. | Review what you tried to do and read the notices in your Instagram app. |
| `613 / 2534040` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `613 / 2018338` | Instagram thinks these messages look unwanted. | Stop sending messages for a while. |
| `* / 2018108` | This person cannot receive messages right now. Nothing was sent. | Try again later. |
| `4 / 2207051` | Instagram thinks this activity looks like spam. | Stop for now, wait a while and check the Instagram app for a notice about your account. |
| `9 / 2207042` | You used the publishing limit of the last 24 hours. | Try again later; `get_publishing_quota` shows what is left. |
| `25 / 2207050` | Instagram has limited your account. | Open the Instagram app, do what it asks, then try again. |
| `100 / 33` | That item was not found, or this account cannot see it. | Check the number or list your posts again to get a fresh one. |
| `190 / 459` | Facebook needs you to confirm something first. | Open Facebook in your browser, finish the pending security check, then try again. |
| `190 / 464` | Facebook needs you to confirm something first. | Open Facebook in your browser, finish the pending security check, then try again. |
| `* / 2207052` | Instagram could not download your media. | The link must be public, direct (no redirects, no login) and a supported file type. |
| `* / 2207027` | Instagram is still processing the file. | Wait a minute, check the status again, then publish. |
| `* / 2207008` | The draft no longer exists on Instagram. | Start the post again from the beginning. |
| `* / 2207020` | The draft expired after 24 hours. | Start the post again from the beginning. |
| `* / 2207026` | Instagram did not accept the video format. | Use an MP4 or MOV with H.264 video and AAC sound; check length and size. |
| `* / 2207004` | The image is too large. | Use a smaller JPEG (under 8 MB). |
| `* / 2207005` | Instagram only accepts JPEG images for posts. | Convert the image to JPEG and try again. |
| `* / 2207009` | The shape of the image is not accepted. | Use a ratio between 4:5 (tall) and 1.91:1 (wide). |
| `* / 2207010` | The caption is not accepted. | Shorten it (at most 2,200 characters, 30 hashtags and 20 mentions). |
| `* / 2207028` | A carousel needs between 2 and 20 items. | Adjust the list and try again. |
| `* / 2207053` | Instagram could not finish receiving the media. | Check that the link works and try again in a few minutes. |
| `* / 2207032` | Instagram could not finish receiving the media. | Check that the link works and try again in a few minutes. |
| `* / 2207001` | Instagram could not finish receiving the media. | Check that the link works and try again in a few minutes. |
| `* / 2207057` | The chosen cover moment is outside the video. | Pick a time within the video length. |
| `* / 2207073` | Instagram does not allow deleting this kind of post through the API. | Delete it in the Instagram app. |
| `190` | Your saved access token expired or was revoked. | Create a new token and save it with `feedhelm credentials set token`. |
| `102` | Your saved access token expired or was revoked. | Create a new token and save it with `feedhelm credentials set token`. |
| `9004` | Instagram could not download your media. | The link must be public, direct (no redirects, no login) and a supported file type. |
| `9007` | Instagram is still processing the file. | Wait a minute, check the status again, then publish. |
| `352` | Instagram did not accept the video format. | Use an MP4 or MOV with H.264 video and AAC sound; check length and size. |
| `36000` | The image is too large. | Use a smaller JPEG (under 8 MB). |
| `36001` | Instagram only accepts JPEG images for posts. | Convert the image to JPEG and try again. |
| `36003` | The shape of the image is not accepted. | Use a ratio between 4:5 (tall) and 1.91:1 (wide). |
| `4` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `17` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `32` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `613` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `341` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `80002` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `80006` | Meta asked this tool to slow down (too many requests). | Wait the number of minutes the message says and do not repeat the command meanwhile. |
| `551` | This person cannot receive messages right now. Nothing was sent. | Try again later. |
| `100` | Instagram did not accept the request. | Check the post or comment number and try again; if it keeps happening, run `feedhelm doctor`. |
| `368` | Meta blocked the action because of its content rules. | Review what you tried to do and read the notices in your Instagram app. |
| `10` | Your app is missing a permission, or the account did not grant it. | Add the permission to your app, create a new access token and save it again. |
| `3` | Your app is missing a permission, or the account did not grant it. | Add the permission to your app, create a new access token and save it again. |
| `200-299` | Your app is missing a permission, or the account did not grant it. | Add the permission to your app, create a new access token and save it again. |
| `1` | A temporary problem at Meta. | Try again in a few minutes. |
| `2` | A temporary problem at Meta. | Try again in a few minutes. |
| `24` | A temporary problem at Meta. | Try again in a few minutes. |
| `-1` | A temporary problem at Meta. | Try again in a few minutes. |
| `-2` | A temporary problem at Meta. | Try again in a few minutes. |

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
