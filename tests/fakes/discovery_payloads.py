"""Fictional Graph answers for the discovery and collaboration reads (nothing captured live)."""


def foreign_media(**overrides: object) -> dict[str, object]:
    item: dict[str, object] = {
        "id": "17950000001",
        "caption": "Look who we met today",
        "media_type": "IMAGE",
        "media_product_type": "FEED",
        "permalink": "https://www.instagram.com/p/EXAMPLE1/",
        "timestamp": "2026-11-20T10:00:00+0000",
        "username": "example_friend",
        "like_count": 12,
        "comments_count": 3,
    }
    for key, value in overrides.items():
        if value is None:
            item.pop(key, None)
        else:
            item[key] = value
    return item


def cursor_only_page(rows: list[dict[str, object]], after: str | None = None) -> dict[str, object]:
    """A page with cursors but no `next` link, the way Meta documents the tags edge."""
    body: dict[str, object] = {"data": rows}
    if after is not None:
        body["paging"] = {"cursors": {"before": "BEFORE1", "after": after}}
    return body


def profile_payload(
    media: list[dict[str, object]] | None = None, after: str | None = None
) -> dict[str, object]:
    profile: dict[str, object] = {
        "id": "17841400000002",
        "username": "example_shop",
        "name": "Example Shop",
        "biography": "Coffee and more. Visit us!",
        "website": "https://example.invalid/shop",
        "followers_count": 2500,
        "follows_count": 80,
        "media_count": 140,
    }
    if media is not None:
        profile["media"] = cursor_only_page(media, after)
    return {"business_discovery": profile, "id": "1784000000"}


def invites_payload(after: str | None = None) -> dict[str, object]:
    rows: list[dict[str, object]] = [
        {
            "media_id": "18078920227752107",
            "media_owner_username": "katrina_example",
            "caption": "Making memories all over the map",
            "media_url": "https://cdn.example.invalid/one.jpg",
        },
        {"media_id": "17938817952064413", "media_owner_username": "john_example", "caption": "Good vibes"},
    ]
    return cursor_only_page(rows, after)
