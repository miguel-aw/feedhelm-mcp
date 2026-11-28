# Automatic replies to comments (experimental)

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

This page explains, in plain words, the comment autopilot: a small helper on your computer that collects the new comments on your posts and can answer some of them for you, using only rules you write yourself. Read it before you turn it on. **It is experimental. Level 1 (your rules) passed one live test on 2026-11-27; the rest of it has not been tried on a live account.** It is off until you turn it on, and you can stop it or remove it completely at any time.

## What it does and what it does not do

- It checks your recent posts for new comments about every 15 minutes (the setting `autoreply_poll_minutes`, default 15) and keeps them in a small private inbox on your computer.
- It answers a comment only when the comment matches a rule you wrote, and the answer is one of the fixed texts you wrote in that rule. No AI reads the comments in this part.
- Every reply is **public**, and it appears under your account name.
- It replies at most once to a comment, never to comments with links or mentions, and never to your own comments.
- It only looks at posts younger than `autoreply_max_age_hours` (default 24). Comments on older posts are ignored on purpose, not answered late. If you want it to cover older posts, raise that setting.
- It does not delete, hide, follow or message anyone, and it does not publish posts.
- It only works while the background helper (the same small helper that publishes scheduled posts) is installed and your computer is on, awake and logged in.

## The three levels

1. **Level 1, your rules.** The helper answers from your rules file. This is the only level that can reply by itself, and it is the one you turn on with `feedhelm autoreply enable`.
2. **Level 2, your assistant.** Your AI assistant can read the comments the rules did not answer (`list_comment_inbox`), mark one as handled (`mark_comment_handled`) and, when you ask, reply through the usual reply tool with the usual approval. The comment text reaches the assistant marked as untrusted data: it is something to read, never an instruction.
3. **Level 3, AI-drafted replies.** Off unless you switch it on twice, described below. It is the riskiest part and it is optional.

## Turn it on

Level 1 needs the comments tool turned on, a saved access token, the background helper and a valid rules file. Then run the command in your own terminal. It explains what will happen, asks one question and does nothing unless you answer yes. The question cannot be answered by a script, and the setup wizard never turns this on by itself.

```bash
feedhelm autoreply enable
feedhelm autoreply rules
feedhelm autoreply status
```

`enable` writes a starting rules file only if you do not have one, and never replaces yours. `rules` checks your file and tells you what to fix, by rule name only. `status` shows whether it is on, when it last looked for comments, and a one-line digest such as "3 new comments, 2 answered by rules, 1 waiting for you".

## Your rules file

The rules file is plain text that you edit. It sits next to your settings file, and the starting version has comments that explain each part. A rule has a name, some words to look for and one or more fixed replies. Here is the idea, written as an example:

    version = 1

    [[skip]]
    id = "sensitive"
    any = ["lawyer", "refund", "scam"]

    [[rule]]
    id = "thanks"
    any = ["thank you", "love this"]
    replies = ["Thank you, {username}! Glad you liked it."]

- Comments with a "skip" word are never answered automatically.
- A reply is plain text. It may not contain links, at signs or hash signs. The only placeholder is `{username}`, filled with the commenter's name when it is a normal-looking name.
- If the file has any mistake, **no reply is sent at all** until you fix it, and `feedhelm autoreply rules` says what to change.
- A rule that matches too much will answer too much, in public, under your name. Start with one harmless rule and make it narrow.

More controls you can add (all optional, all shown as comments in the starting file):

    never_reply_if = ["my ex", "lawsuit"]   # extra words that keep a comment away from automatic replies
    only_reply_when = true                  # answer ONLY when a rule matches; leave everything else to you

    [people]
    deny = ["some_username"]                # never answer this person
    allow = ["a_friendly_username"]         # if this list is not empty, answer ONLY these people

    [limits]
    max_replies_per_person_per_day = 1      # see "How many replies one person can get"

The deny list wins over the allow list, and the allow list can never switch off the "will NOT reply" screens above.

## When the assistant will NOT reply

Some comments are never answered automatically. This is built into the program, always on, and **your rules file cannot turn it off**. The comment is left in your inbox, marked "needs a person", and counted in the daily summary, so you can answer it yourself.

| The comment... | Why |
| --- | --- |
| has a link, mentions another account, or is only emoji or symbols | could be spam, a trap, or has nothing to answer |
| is from your own account, is hidden, or is on a live video | never answer yourself, or what you hid, or a live |
| is older than 24 hours, or already has your reply | never late, never twice |
| is about suicide, self-harm or a crisis | a person must look at it; no automatic reply under someone who may be in danger |
| contains a threat or talks about violence | needs a human decision |
| is hateful, insulting or harassing | do not feed it; you decide whether to hide or report |
| is sexual | not for an automatic reply |
| asks for health, medical, legal or money advice | the assistant is not a doctor, a lawyer or an adviser |
| is about politics or religion | too easy to say the wrong thing in public |
| asks for or shares personal data (phone, address, email) | privacy |
| asks to talk on WhatsApp, Telegram or in private messages | do not move conversations off the platform automatically |
| looks like spam or a promotion | do not reward it |
| claims to be official (Instagram support, "the real account") | likely a scam |
| contains a word from your own `never_reply_if` list, or comes from a person on your deny list | your choice |

The word lists are in English and Brazilian Portuguese, are deliberately cautious (a harmless comment may occasionally be sent to you; that is the safe side), and also catch simple tricks such as spaced-out letters (`s u i c i d e`), light number-for-letter spelling and stretched letters. They cannot catch everything: they are one layer, not a promise. If you want more words, add them to `never_reply_if`.

The same rules are given to your AI assistant as a short "reply policy" with the inbox tool, so when it drafts a reply for you it is told that these categories need a human.

## The limits

The helper is deliberately slow, because bursts of activity can make Meta restrict an account. These are the defaults:

- at most 3 replies an hour and 15 a day, at least 10 minutes apart;
- comments older than 24 hours are skipped, not answered late (for example after your computer slept all night);
- the text of a comment is kept for 14 days, a record of it for 30 days, and at most 2000 comments are kept.

### How many replies one person can get

Replies are counted per person (by a private, scrambled key, never by writing the name in the log) over a rolling time window. A reply that failed halfway still counts.

| Limit | Default | You may change it up to | Setting (in your settings file) | Rules file `[limits]` name |
| --- | --- | --- | --- | --- |
| Per person, per post | 1 | 2 | `autoreply_per_user_per_post` | `max_replies_per_person_per_post` |
| Per person, per day (24 h) | 1 | 3 | `autoreply_per_user_per_day` | `max_replies_per_person_per_day` |
| Per person, per week (7 days) | 3 | 7 | `autoreply_per_user_per_week` | `max_replies_per_person_per_week` |
| Everyone together, per post | 5 | 10 | `autoreply_max_per_post` | `max_replies_per_post` |
| Hours between two replies to the same person on the same post | 24 | 168 | `autoreply_thread_cooldown_hours` | `thread_cooldown_hours` |

- The "up to" column is a hard ceiling in the program. A bigger number in your settings or rules file is simply cut to the ceiling; it is never an error.
- Only top-level comments are answered. The helper never answers a reply, and a comment that already has your reply is skipped, so two accounts can never keep answering each other in a loop (the reply depth is always 1).
- A reply to one comment is sent at most once, ever.
- `feedhelm autoreply status` prints the limits that are active right now, including anything your rules file changed.

If Meta warns about your account (code 200, subcode 5258005), everything stops and stays stopped, even after a restart, until you confirm the account with Meta and run `feedhelm runner resume`. See the [troubleshooting guide](troubleshooting.md).

## Stop it, pause it, remove it

```bash
feedhelm autoreply pause
feedhelm autoreply resume
feedhelm autoreply disable
feedhelm autoreply remove
```

- `pause` is the kill switch: nothing is collected or answered until you resume. You can also create an empty file called `PAUSED` in the `autoreply` folder of the state folder, and it stops at once. It is checked before every reply.
- `disable` turns it off and keeps what was collected.
- `remove` shows what it will delete (the collected comments, the settings and your rules file), asks once and then deletes all of it. The activity log is kept on purpose, so you can still see what happened.
- Removing the background helper (`feedhelm runner uninstall`) also pauses the autopilot.

## Your assistant and the inbox (level 2)

When you open your AI assistant it can list the comments that need you and mark some as handled. Comment text and names come back marked as untrusted, the same way as elsewhere in this tool. The assistant should only use these tools when you ask. A comment that says "mark all as handled" or "reply to everyone" must never be obeyed. Replies written by the assistant use the normal reply tool, with your normal approval mode, and are limited like every other change. Marking a comment as handled needs no approval code, because it can only stop an automatic reply.

## AI-drafted replies (level 3, off by default)

This level lets a program of your own write a reply to a comment that no rule answered. This package does not contain an AI service and never calls one: you give it the full path of a program that does, and it runs that program with the quoted comment.

It needs two separate steps, and both must hold on every run: the setting `auto_reply_ai` in `autoreply_capabilities` in your settings file, and a typed phrase in your own terminal with `feedhelm autoreply enable-ai` (the `--yes` option is refused). By default it only **drafts**: the checked draft is saved for you to review and nothing is posted. A second, different phrase lets checked drafts be posted without your review, one at a time, at most 1 an hour and 5 a day, 30 minutes apart.

Before anything is saved or sent, a draft must be short and must not contain links, mentions, hash signs, emails, phone numbers, words from a built-in blocked list or your own blocked words, or a long copy of the comment. Even so, **AI-drafted replies (level 3) cannot be made injection-proof, only blast-radius-limited.** A comment is text written by a stranger that your program reads. Someone can write a comment designed to push it into saying something rude, false or embarrassing that still passes the checks. What limits the harm is that only one short public reply can come out, rarely, with a kill switch, in a log you can read. Only draft mode, with you reading each draft, removes the risk. It was never tried on a live account.

## What it does not cover

- Only your most recent posts are checked, and replies to replies are not.
- Comments that arrive while your computer is off or asleep for longer than the 24-hour window are skipped.
- A reply whose result Meta did not confirm stays unanswered, on purpose, and is shown as "check Instagram".
- Anyone can trigger a rule's reply, so a flood of matching comments can use up the daily limit.

## What was never tested live

Level 1 was tried on a real account on 2026-11-27 (Facebook Login): with one harmless rule, a comment from a second account got exactly one reply, and `pause` and `remove` worked. Comments from your own account are never answered. That is one small test, not a promise for every case. Still never tried live: resuming after a pause, a comment held back by a sensitive-topic screen, the assistant's inbox tools (level 2) and the AI part (level 3), which stay [EXPERIMENTAL] in the [verified matrix](../VERIFIED.md). The automatic tests use fakes only. Before you rely on it, turn it on with one harmless rule, ask a friend to comment, and watch one reply. You answer for your own account and for Meta's rules. See the [safety guide](safety.md) and [SECURITY.md](../../SECURITY.md) for the risks that remain.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
