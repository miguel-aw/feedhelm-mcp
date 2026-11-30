# What Meta does not allow after publishing

> **Unofficial project. Not affiliated with, endorsed by or sponsored by Meta Platforms, Inc.**

Read this before you let an assistant publish for you. Some things cannot be undone, and some cannot even be edited. This page says which, in plain words. The tool itself never promises an undo that Meta does not offer, and an assistant can ask it for the same list with the `get_write_limits` tool.

## Before you publish

- A published caption **cannot be edited**.
- The picture or video of a published post **cannot be replaced**.
- One item inside a carousel **cannot be edited, replaced or deleted on its own**. Only the whole carousel can be deleted.
- A comment **cannot be edited**.
- The only way to correct a post is to **delete and republish** it. The likes and comments of the old post are lost.
- A post can go out while Meta silently drops the caption. After publishing, the tool reads the post back and tells you; check it.
- This tool has no way to take back a message you sent.

If you are not sure, ask for a dry run first or keep approval in `confirm` mode, where nothing is published until you give a one-time code.

## What you can change, and how

A tool keeps the [EXPERIMENTAL] mark until it has been tried on a real account. Several were (see the dates below). The [verified matrix](../VERIFIED.md) lists what was tested live and what was not.

### Delete a post

`delete_media` [EXPERIMENTAL] deletes one of your posts and cannot be undone. Meta documents this only for accounts connected through Facebook login. With the Instagram login the tool refuses, and you delete the post in the Instagram app. Whether it works is not confirmed: one real call (2026-11-27) was refused by Meta because the token lacked the `instagram_manage_contents` permission, and the post stayed.

### Turn comments on or off

`set_comments_enabled` [EXPERIMENTAL] turns comments on or off for one post. It does not work for live videos.

### Hide or show a comment

`set_comment_hidden` hides or shows one comment at a time (tried live on 2026-11-24, both directions). A hidden comment cannot be replied to until you show it. Your own comments stay visible. After the change the tool reads the comment back by its id and tells you whether it is hidden. A hidden comment is not listed by `list_comments` or `list_comment_replies` (its replies disappear with it), so keep its id: it is in the result and in `list_audit_log` (the result id). To show it again, call `set_comment_hidden` with that `comment_id` and `hidden=false`.

### Delete a comment

`delete_comment` deletes one comment at a time (tried live on 2026-11-26, one comment). This is final. To change a reply you wrote, delete it and write a new one.

### Cancel a scheduled post

`cancel_scheduled` cancels a scheduled post that has not started yet. It needs no approval code, because it only reduces what is posted.

### Move a scheduled post

`reschedule_scheduled` moves a waiting or missed scheduled post to a new time. In `confirm` mode it needs an approval code.

## The full list of limits

Each item says whether the thing is allowed, how sure we are, and what it means for you. "Not verified" means the rule comes from Meta's documentation and was never confirmed on a real account.

### Publishing

<!-- limit:caption_edit -->
- **Edit a caption.** Not allowed (confidence high). A published caption cannot be edited. The only way to correct it is to delete the post and republish it, and the likes and comments of the old post are lost.

<!-- limit:media_replace -->
- **Replace the picture or video.** Not allowed (confidence high). The picture or video of a published post cannot be replaced. To change it, delete the post and republish it; the likes and comments of the old post are lost.

<!-- limit:publish_caption_silently_dropped -->
- **A caption can be dropped silently.** Allowed (confidence medium). A post can be published successfully while the caption is silently dropped. After publishing, always read the post back and check that the caption is really there.

<!-- limit:carousel_child_edit -->
- **Edit or replace one item of a carousel.** Not allowed (confidence high). One picture or video inside a carousel cannot be edited or replaced on its own. Only the whole carousel can be deleted and published again.

<!-- limit:correction_is_delete_and_republish -->
- **Correct a published post.** Allowed (confidence high). The only way to correct a published post is to delete it and republish it. The likes and comments of the old post are lost.

<!-- limit:resumable_upload -->
- **Send a video straight to Instagram.** Not verified (confidence medium). Sending a video straight to Instagram without your own bucket (resumable upload) only works for accounts connected through Facebook, is off by default and was not yet confirmed live.

<!-- limit:carousel_max_items -->
- **Carousel size.** Allowed (confidence high). A carousel can hold up to 10 pictures or videos here. Instagram may allow more later; this limit is kept until it is confirmed on a live account.

<!-- limit:ai_label_read_back -->
- **AI label and caption check after publishing.** Allowed (confidence medium). After publishing, the post is read back to check the AI label and the caption, and the result is reported plainly. Instagram does not always return the label.

### Deleting posts

<!-- limit:carousel_child_delete -->
- **Delete one item of a carousel.** Not allowed (confidence high). One picture inside a carousel cannot be deleted on its own. Only the whole carousel can be deleted.

<!-- limit:media_delete -->
- **Delete a post.** Not verified (confidence medium). Deleting a post is documented by Instagram only for some ways of connecting an account, so it may fail depending on your login type. One real call was tried (2026-11-27) and Meta refused it for a missing permission, so it is not confirmed and must not be relied on.

<!-- limit:media_delete_facebook_login -->
- **Delete a post (Facebook login).** Not verified (confidence medium). When your account is connected through Facebook, Instagram documents deleting a post and it needs the instagram_manage_contents permission. One real call was tried live (2026-11-27) and Meta refused it because the token lacked that permission, so it is not confirmed.

<!-- limit:media_delete_instagram_login -->
- **Delete a post (Instagram login).** Not allowed (confidence medium). When your account is connected with the Instagram login, Instagram does not document deleting a post, so this tool refuses. Delete the post in the Instagram app.

### Comments

<!-- limit:comment_edit -->
- **Edit a comment.** Not allowed (confidence high). A comment cannot be edited. To change a reply, delete it and write a new one. A comment can also be hidden or shown again.

<!-- limit:comment_reply_hide_delete_toggle -->
- **Reply to, hide, show or delete a comment.** Allowed (confidence high). Replying to a comment, hiding or showing it, and deleting it are all possible.

<!-- limit:comment_toggle -->
- **Turn comments on or off for a post.** Not verified (confidence medium). Turning comments on or off for a post is documented by Instagram, but it was not yet confirmed live. It does not work for live videos.

<!-- limit:comment_reply_hidden -->
- **Reply to a hidden comment.** Not allowed (confidence high). A hidden comment cannot be replied to. Show it first, then reply.

<!-- limit:comment_live_video -->
- **Comments on live videos.** Not allowed (confidence high). Comments on live videos cannot be handled here. Use the Instagram app.

<!-- limit:comment_hide_owner_comment -->
- **Hide your own comment.** Not allowed (confidence high). Your own comments always stay visible to you and to others, even if you try to hide them.

<!-- limit:comment_moderation_live -->
- **Comment tools on a real account.** Not verified (confidence medium). Replying to a reply was built from Meta's docs and never tried live. Replying to one top-level comment worked live (2026-11-23), hiding and showing one comment worked live (2026-11-24) and deleting one comment worked live (2026-11-26), all on Facebook Login.

### Direct messages

<!-- limit:dm_window_standard -->
- **When you can answer a message.** Allowed (confidence high). You can answer within 24 hours of the person's last message.

<!-- limit:dm_human_agent -->
- **The 7-day human support window.** Not allowed (confidence high). The 7-day window for human support needs Meta app review and business verification, so it is not offered.

<!-- limit:dm_ctd_ad -->
- **Longer windows after ads.** Not allowed (confidence medium). Longer windows after ads cannot be detected here, so they are not used.

<!-- limit:private_reply -->
- **Private message in reply to a comment.** Not allowed (confidence high). A private message answering a comment is not offered, because it would reach someone who never wrote to the account.

<!-- limit:dm_last_20_messages -->
- **How much of a conversation can be read.** Allowed (confidence high). Only the 20 most recent messages of a conversation can be read.

<!-- limit:dm_text_only -->
- **What a reply can contain.** Allowed (confidence high). Replies are text only, up to 1000 bytes. Pictures, link cards and voice are not sent.

<!-- limit:dm_moves_to_general -->
- **Where a conversation goes after you reply.** Allowed (confidence medium). Replying moves the conversation to the General folder of your Instagram inbox.

<!-- limit:dm_requests_30_days -->
- **Old message requests.** Allowed (confidence medium). Message requests with no activity for 30 days are no longer shown.

<!-- limit:dm_standard_access_role_only -->
- **Whose messages you can reach.** Not verified (confidence medium). Until your Meta app has Advanced Access, Instagram may only let it read or answer messages from people who have a role on the app. Test with a second account that has such a role.

<!-- limit:dm_unified_login_node -->
- **Reading messages on a Facebook-linked connection.** Not verified (confidence medium). Reading messages on a connection linked to Facebook is not confirmed yet. Some connections need a Page token, which this version does not support.

<!-- limit:dm_send_live -->
- **Answering a message on a real account.** Not verified (confidence medium). Answering a message was built from Meta's documentation and never tried live on a real account.

## What was never tested live

See the [verified matrix](../VERIFIED.md) for what has a dated live test. Still not tried live: publishing a Reel by link or from a local file, publishing a picture or a carousel from local files, the resumable upload route, every direct-message tool, insights and metrics (the token lacked `instagram_manage_insights`), deleting a post (the token lacked `instagram_manage_contents`, so Meta refused), the items inside a carousel, turning comments on or off for a post, the scheduler across sleep and wake, the missed-post policy and the uninstall of the helper. Anything marked [EXPERIMENTAL] or "Not verified" above can behave differently on your account, and you answer for what you do with it.

---

Instagram and Meta are trademarks of Meta Platforms, Inc.
