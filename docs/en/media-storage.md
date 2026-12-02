# Media storage (optional): your own bucket on Cloudflare R2

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

This page is only for people who want to publish pictures, carousels or Reels from **files on their own computer**. Publishing from public links works without any of it, so you can skip this page and come back later.

Instagram can only fetch a file from a public web address. To publish from a file, the tool first uploads it to a storage bucket that you own, gives Instagram the public address, and (if you leave the default on) deletes the file afterwards. The guided setup (`feedhelm setup`, with the `feedhelm-connect` guide for Claude in Chrome) can walk you through creating that bucket.

## What was checked and what was not

- The route (a Cloudflare R2 bucket with a public address, used to publish a picture, a carousel and a Reel from local files) was used live by the project owner on 2026-11-30. See the [verified matrix](../VERIFIED.md).
- This guided stage was run live by the owner on 2026-12-02 in the English Cloudflare dashboard, on an account that already had R2 active, so no card was asked. Sign in, bucket, public address, API token, saving the keys and a real upload, public read and delete all worked, and a token limited to one bucket was refused on another bucket.
- **Not verified:** the Portuguese menu names, whether a brand new account is asked for a card, a custom domain, the lifecycle rule and a run by a non-technical person.
- The steps below follow Cloudflare's English documentation and the owner's live use. This guided stage was **not** tried from start to finish with a non-technical person, and the **Portuguese menu names in the Cloudflare dashboard were not checked**. Cloudflare changes its screens: trust the screen over this page and ask the assistant to describe what it sees.

## What it costs, honestly

- R2 has a free tier: 10 GB of storage, monthly limits on operations and free downloads (see the R2 pricing page in Cloudflare's documentation). A few posts a day stays far inside it.
- Above the free tier it charges, and it has **no spending cap of its own**. It may also ask for a payment card when you activate R2. Whether to give a card is your decision. If you do not want to, skip this page: public links still work.

## Before you start

- Install the tool with the `s3` add-on, as the [install guide](install.md) explains, or the file tools answer that the add-on is missing.
- Have a Cloudflare account, or be ready to create one. You type every login, password, 2FA code, CAPTCHA and card detail yourself. The assistant waits and never sees them.
- Placeholders used below: `<bucket_name>` is the bucket name, `<account_id>` the Cloudflare Account ID and `<public_url>` the public address of the bucket.

## 1. Sign in or sign up

Open the Cloudflare dashboard. Sign in, or create an account and confirm your email. **The assistant stops here** until you say you are done.

## 2. Open R2

In the dashboard menu open Storage and databases, then R2. If R2 asks you to activate a plan, **the assistant stops**: any card or billing detail is typed by you only.

## 3. Create the bucket

Choose a name with lower-case letters, numbers and hyphens only (3 to 63 characters), for example `feedhelm-media-` followed by six random characters. The assistant suggests a name and you approve it. The form's defaults (location Automatic, Standard storage class) are right; keep them and choose no jurisdiction. Create one bucket only.

## 4. Turn on the public address

Open the bucket's Settings and enable the public development address (`r2.dev`). Cloudflare opens a dialog that asks you to **type a confirmation word** (`allow`) to allow public access: you type it, the assistant never does. Then note the public address `<public_url>`.

Know the limits of this address: it is meant for development, it has rate limits and no cache. For a few posts a day it usually works, but it is not guaranteed, and anything in the bucket can be read by anyone who has the link. A custom domain on Cloudflare is the better address later; it needs a domain you own and is not covered here.

## 5. Find the Account ID

The Account ID is not secret. It appears in the dashboard (for example in the R2 overview, next to the account details). The S3 address is `https://<account_id>.r2.cloudflarestorage.com`; the bucket's General card also shows it.

## 6. Create the API token

In R2 open the API Tokens page and choose Create Account API token. The form's defaults are unsafe, so set them on purpose:

- Permission: the form preselects "Object Read only". Change it to **Object Read & Write**, the permission called Object Read and Write in this guide (never Admin).
- Bucket scope: the form defaults to "Apply to all buckets". Change it to **Apply to specific buckets only** and pick the one bucket you created.
- Leave TTL and IP address filtering alone unless you know you need them.

The assistant reads these choices back and waits for your explicit yes before the final create click.

**The assistant stops at the screen that shows the keys.** It shows three values:

1. **Token value**: a Cloudflare API token. You do **not** need it. Do not copy it or save it; ignore it.
2. **Access Key ID**: 32 hexadecimal characters. Needed.
3. **Secret Access Key**: 64 hexadecimal characters. Needed, and shown only once.

## 7. Save the keys without the assistant seeing them

While the keys are on screen the assistant does not look at the page. You click Copy next to the Access Key ID (not the Token value) and say "copied"; the assistant runs the first command below and reads only its masked answer. Then you do the same for the Secret Access Key (again not the Token value):

```bash
feedhelm credentials set s3-access-key-id --from-clipboard
feedhelm credentials set s3-secret-access-key --from-clipboard
```

The command checks the shape without ever showing the value. If an Access Key ID is not 32 hexadecimal characters, or a Secret Access Key is not 64, it says "this does not look like an R2 key (expected N hexadecimal characters)" and saves nothing; a value that looks like a Cloudflare token is named as probably the Token value. If your storage is not Cloudflare R2, run the command in your own terminal with `--any-provider` to skip this check.

You can also run the same commands without `--from-clipboard` in your own terminal and paste the value at the hidden prompt. If a key ever shows up in a chat, delete that token in the dashboard, create a new one and save the new keys. Practise the hand-off first with the fake token (`feedhelm credentials rehearse --write-page`, see the [setup guide](setup-guide.md)). The practice run does not include this stage: there is no fake bucket page.

## 8. Save the other three values

They are not secret, but they are saved with the same command family (there is no option that takes a value). Copy each one and run its command:

```bash
feedhelm credentials set s3-bucket --from-clipboard
feedhelm credentials set media-base-url --from-clipboard
feedhelm credentials set s3-endpoint --from-clipboard
```

The values are, in order, `<bucket_name>`, `<public_url>` (https, no file name) and `https://<account_id>.r2.cloudflarestorage.com`.

## 9. Check

```bash
feedhelm doctor
```

A pass means all five values are saved and the public address looks valid. A warning about the `r2.dev` address is expected (see step 4). The checkup makes no call to Cloudflare, so it does not prove an upload works: the first real upload happens when you publish a file, and the tool always shows a dry run first. If something is missing, the checkup names the command to run. To skip the stage during `feedhelm setup`, answer no: it says that media storage is not configured and that publishing from public links still works.

Optional: in the bucket's settings you can add a lifecycle rule that deletes old files after some days (7 to 30 is sensible). Deleting too early can break a post that is still being prepared.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
