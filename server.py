#!/usr/bin/env python3
"""
GetLate MCP Server - Extended with Twitter Thread Support

Extends official late-mcp server with Twitter thread scheduling capabilities.
Follows same architecture and patterns as base server.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from late import Late, MediaType, PostStatus
from late.models._generated.models import TwitterPlatformData, ThreadItem
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Cache for documentation content
_docs_cache: dict[str, tuple[str, datetime]] = {}
_DOCS_URL = "https://docs.getlate.dev/llms-full.txt"
_CACHE_TTL_HOURS = 24

# Initialize MCP server with same pattern as base
mcp = FastMCP(
    "Late Extended",
    instructions="""
    Extended Late API server for social media scheduling.
    Adds Twitter thread scheduling to base Late API functionality.

    Available tools are prefixed by resource:
    - accounts_*   : Manage connected social media accounts
    - profiles_*    : Manage profiles (groups of accounts)
    - posts_*       : Create, list, update, delete posts
    - twitter_*     : Twitter-specific features (threads)
    - media_*       : Upload images and videos
    - docs_*        : Search Late API documentation
    """,
)


def _get_client() -> Late:
    """Get Late client with API key from environment."""
    api_key = os.getenv("LATE_API_KEY", "")
    if not api_key:
        raise ValueError("LATE_API_KEY environment variable is required")

    base_url = os.getenv("LATE_BASE_URL", None)
    return Late(api_key=api_key, base_url=base_url)


def _get_twitter_platform_data(post):
    """Get Twitter platform-specific data from a post.

    Searches through all platforms to find the Twitter platform,
    not just the first one.

    Returns:
        tuple: (platform_object, TwitterPlatformData or None)
    """
    if not post.platforms:
        return None, None

    for platform in post.platforms:
        if platform.platform == "twitter":
            if isinstance(platform.platformSpecificData, TwitterPlatformData):
                return platform, platform.platformSpecificData
            return platform, None

    return None, None


# ============================================================================
# VALIDATION + SERIALIZATION HELPERS
# ============================================================================

MAX_TWEETS = 25
MAX_TWEET_CHARS = 280
MAX_MEDIA_PER_TWEET = 4


def _model_dump(value: Any) -> Any:
    """Serialize Pydantic models to JSON-safe dicts."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", by_alias=True, exclude_none=True)
    if hasattr(value, "dict"):
        return value.dict(by_alias=True, exclude_none=True)
    return value


def _get_timezone(tz_name: str) -> tuple[timezone | ZoneInfo, str] | None:
    """Resolve IANA timezone name to tzinfo (defaults to UTC)."""
    tz_name = tz_name or "UTC"
    try:
        return ZoneInfo(tz_name), tz_name
    except ZoneInfoNotFoundError:
        return None


def _validate_tweet_texts(tweets: list[str]) -> str | None:
    if not tweets:
        return "ERROR: No tweet content provided"
    if len(tweets) > MAX_TWEETS:
        return f"ERROR: Twitter threads cannot exceed {MAX_TWEETS} tweets"
    for idx, tweet in enumerate(tweets, 1):
        if not tweet:
            return f"ERROR: Tweet {idx} is empty"
        if len(tweet) > MAX_TWEET_CHARS:
            return (
                f"ERROR: Tweet {idx} exceeds {MAX_TWEET_CHARS} characters "
                f"({len(tweet)})"
            )
    return None


def _infer_media_type(url: str) -> MediaType:
    cleaned = url.split("?", 1)[0].split("#", 1)[0].lower()
    if any(cleaned.endswith(ext) for ext in [".mp4", ".mov", ".avi", ".webm", ".m4v"]):
        return MediaType.VIDEO
    if cleaned.endswith(".gif"):
        return MediaType.GIF
    return MediaType.IMAGE


def _validate_thread_items(items: list[dict[str, Any]]) -> str | None:
    if not items:
        return "ERROR: No thread items provided"
    if len(items) > MAX_TWEETS:
        return f"ERROR: Twitter threads cannot exceed {MAX_TWEETS} tweets"

    for idx, item in enumerate(items, 1):
        if not isinstance(item, dict):
            return f"ERROR: Thread item {idx} must be an object"
        content = item.get("content")
        if not isinstance(content, str):
            return f"ERROR: Thread item {idx} must have string 'content' field"
        content = content.strip()
        if not content:
            return f"ERROR: Thread item {idx} content is empty"
        if len(content) > MAX_TWEET_CHARS:
            return (
                f"ERROR: Tweet {idx} exceeds {MAX_TWEET_CHARS} characters "
                f"({len(content)})"
            )
        item["content"] = content

        media_urls = item.get("media_urls") or []
        if media_urls and not isinstance(media_urls, list):
            return f"ERROR: Thread item {idx} media_urls must be a list"
        if len(media_urls) > MAX_MEDIA_PER_TWEET:
            return f"ERROR: Thread item {idx} exceeds {MAX_MEDIA_PER_TWEET} media items"

        if media_urls:
            media_types = []
            cleaned_urls = []
            for url in media_urls:
                if not isinstance(url, str) or not url.strip():
                    return f"ERROR: Thread item {idx} has an invalid media URL"
                cleaned = url.strip()
                cleaned_urls.append(cleaned)
                media_types.append(_infer_media_type(cleaned))
            video_or_gif = [t for t in media_types if t in (MediaType.VIDEO, MediaType.GIF)]
            if video_or_gif and len(media_urls) > 1:
                return (
                    f"ERROR: Thread item {idx} can include only 1 video/GIF and "
                    "no other media"
                )
            item["media_urls"] = cleaned_urls

    return None


# ============================================================================
# ACCOUNTS
# ============================================================================


@mcp.tool()
def accounts_list() -> str:
    """List all connected social media accounts.

    Returns the platform, username, and account ID for each connected account.
    Use this to find account IDs needed for creating posts.
    """
    client = _get_client()
    response = client.accounts.list()
    accounts = response.accounts or []

    if not accounts:
        return "No accounts connected. Connect accounts at https://getlate.dev"

    lines = [f"Found {len(accounts)} connected account(s):\n"]
    for acc in accounts:
        username = acc.username or acc.displayName or acc.field_id
        lines.append(f"- {acc.platform}: {username} (ID: {acc.field_id})")

    return "\n".join(lines)


@mcp.tool()
def accounts_get(platform: str) -> str:
    """Get account details for a specific platform.

    Returns username and ID for the first account matching the platform.

    Args:
        platform: Platform name: twitter, instagram, linkedin, tiktok, bluesky, facebook, youtube, pinterest, threads
    """
    client = _get_client()
    response = client.accounts.list()
    accounts = response.accounts or []

    matching = [a for a in accounts if a.platform and a.platform.lower() == platform.lower()]

    if not matching:
        available = list({a.platform for a in accounts if a.platform})
        return f"No {platform} account found. Available: {', '.join(available)}"

    acc = matching[0]
    return f"Platform: {acc.platform}\nUsername: {acc.username or 'N/A'}\nID: {acc.field_id}"


# ============================================================================
# PROFILES
# ============================================================================


@mcp.tool()
def profiles_list() -> str:
    """List all profiles.

    Profiles group multiple social accounts together for easier management.
    """
    client = _get_client()
    response = client.profiles.list()
    profiles = response.profiles or []

    if not profiles:
        return "No profiles found."

    lines = [f"Found {len(profiles)} profile(s):\n"]
    for profile in profiles:
        default = " (default)" if profile.isDefault else ""
        color = f" [{profile.color}]" if profile.color else ""
        lines.append(f"- {profile.name}{default}{color} (ID: {profile.field_id})")
        if profile.description:
            lines.append(f"  Description: {profile.description}")

    return "\n".join(lines)


@mcp.tool()
def profiles_get(profile_id: str) -> str:
    """Get details of a specific profile.

    Get details of a specific profile including name, description, and color.

    Args:
        profile_id: The profile ID (required)
    """
    client = _get_client()
    response = client.profiles.get(profile_id)
    profile = response.profile
    if not profile:
        return f"Profile {profile_id} not found."

    lines = [
        f"Name: {profile.name}",
        f"ID: {profile.field_id}",
        f"Default: {'Yes' if profile.isDefault else 'No'}",
    ]
    if profile.description:
        lines.append(f"Description: {profile.description}")
    if profile.color:
        lines.append(f"Color: {profile.color}")

    return "\n".join(lines)


@mcp.tool()
def profiles_create(name: str, description: str = "", color: str = "") -> str:
    """Create a new profile.

    Create a new profile for grouping social accounts.

    Args:
        name: Profile name (required)
        description: Optional description
        color: Optional hex color (e.g., '#4CAF50')
    """
    client = _get_client()

    params: dict[str, str] = {"name": name}
    if description:
        params["description"] = description
    if color:
        params["color"] = color

    response = client.profiles.create(**params)
    profile = response.profile

    return f"Profile created!\nName: {profile.name if profile else 'N/A'}\nID: {profile.field_id if profile else 'N/A'}"


@mcp.tool()
def profiles_update(
    profile_id: str,
    name: str = "",
    description: str = "",
    color: str = "",
    is_default: bool = False,
) -> str:
    """Update an existing profile.

    Update an existing profile. Only provided fields will be changed.

    Args:
        profile_id: The profile ID to update (required)
        name: New name (leave empty to keep current)
        description: New description (leave empty to keep current)
        color: New hex color (leave empty to keep current)
        is_default: Set as default profile
    """
    client = _get_client()

    params: dict[str, str | bool] = {}
    if name:
        params["name"] = name
    if description:
        params["description"] = description
    if color:
        params["color"] = color
    if is_default:
        params["is_default"] = True

    if not params:
        return "No changes specified. Provide at least one field to update."

    response = client.profiles.update(profile_id, **params)
    profile = response.profile

    return f"Profile updated!\nName: {profile.name if profile else 'N/A'}\nID: {profile.field_id if profile else 'N/A'}"


@mcp.tool()
def profiles_delete(profile_id: str) -> str:
    """Delete a profile.

    Delete a profile. The profile must have no connected accounts.

    Args:
        profile_id: The profile ID to delete (required)
    """
    client = _get_client()
    client.profiles.delete(profile_id)
    return f"Profile {profile_id} deleted"


# ============================================================================
# POSTS
# ============================================================================


@mcp.tool()
def posts_list(status: str = "", limit: int = 10) -> str:
    """List posts with optional filtering.

    List posts with optional filtering by status.
    Status options: draft, scheduled, published, failed

    Args:
        status: Filter by status: draft, scheduled, published, failed. Leave empty for all posts
        limit: Maximum number of posts to return. Default: 10
    """
    client = _get_client()
    params: dict[str, str | int] = {"limit": limit}
    if status:
        params["status"] = status

    response = client.posts.list(**params)
    posts = response.posts or []

    if not posts:
        return f"No posts found{f' with status {status}' if status else ''}."

    lines = [f"Found {len(posts)} post(s):\n"]
    for post in posts:
        content = post.content or ""
        content_preview = content[:60] + "..." if len(content) > 60 else content
        platforms = ", ".join(
            t.platform or "?" for t in (post.platforms or [])
        )
        post_status = post.status.value if post.status else "unknown"
        lines.append(f"- [{post_status}] {content_preview}")
        lines.append(f"  Platforms: {platforms} | ID: {post.field_id}")

    return "\n".join(lines)


@mcp.tool()
def posts_get(post_id: str) -> str:
    """Get details of a specific post.

    Get full details of a specific post including content, status, and scheduling info.

    Args:
        post_id: The post ID to retrieve (required)
    """
    client = _get_client()
    response = client.posts.get(post_id)
    post = response.post
    if not post:
        return f"Post {post_id} not found."

    content = post.content or ""
    content_preview = content[:100] + "..." if len(content) > 100 else content
    platforms = ", ".join(t.platform or "?" for t in (post.platforms or []))

    status = post.status.value if post.status else "unknown"
    lines = [
        f"Post ID: {post.field_id}",
        f"Status: {status}",
        f"Platforms: {platforms}",
        f"Content: {content_preview}",
    ]

    if post.scheduledFor:
        lines.append(f"Scheduled for: {post.scheduledFor}")

    if hasattr(post, "publishedAt") and post.publishedAt:
        lines.append(f"Published at: {post.publishedAt}")

    if post.metadata and post.metadata.get("error"):
        lines.append(f"Error: {post.metadata['error']}")

    return "\n".join(lines)


@mcp.tool()
def posts_create(
    content: str,
    platform: str,
    is_draft: bool = False,
    publish_now: bool = False,
    schedule_minutes: int = 0,
    media_urls: str = "",
    title: str = "",
) -> str:
    """Create a social media post (draft, scheduled, or immediate).

    Create a social media post. Can be saved as DRAFT, SCHEDULED, or PUBLISHED immediately.

    IMPORTANT - Choose the correct mode based on user intent:

    DRAFT MODE (is_draft=True)
    Use when user says: "draft", "save for later", "don't publish", "save it"
    Post is saved but NOT published and NOT scheduled.

    IMMEDIATE MODE (publish_now=True)
    Use when user says: "publish now", "post now", "immediately", "right now"
    Post goes live IMMEDIATELY.

    SCHEDULED MODE (default)
    Use when user says: "schedule", "in X minutes/hours", "at 3pm", "tomorrow"
    Post is scheduled for future publication.

    Args:
        content: The post text/content (required)
        platform: Target platform: twitter, instagram, linkedin, tiktok, bluesky, facebook, youtube, pinterest, threads (required)
        is_draft: Set to True to save as DRAFT (not published, not scheduled)
        publish_now: Set to True to publish IMMEDIATELY
        schedule_minutes: Minutes from now to schedule. Only used when is_draft=False AND publish_now=False. Default: 60
        media_urls: Comma-separated URLs of media files to attach (images, videos)
        title: Post title (required for YouTube, recommended for Pinterest)
    """
    client = _get_client()

    # Find account for platform
    accounts_response = client.accounts.list()
    accounts = accounts_response.accounts or []
    matching = [a for a in accounts if a.platform and a.platform.lower() == platform.lower()]

    if not matching:
        available = list({a.platform for a in accounts if a.platform})
        return f"No {platform} account connected. Available platforms: {', '.join(available)}"

    account = matching[0]

    # Build request
    params: dict[str, Any] = {
        "content": content,
        "platforms": [
            {
                "platform": account.platform,
                "accountId": account.field_id,
            }
        ],
    }

    if title:
        params["title"] = title

    # Add media items if provided
    if media_urls:
        urls = [u.strip() for u in media_urls.split(",") if u.strip()]
        media_items = []
        for url in urls:
            media_type = _infer_media_type(url)
            media_items.append({"type": media_type, "url": url})
        params["media_items"] = media_items

    if is_draft:
        params["is_draft"] = True
    elif publish_now:
        params["publish_now"] = True
    else:
        minutes = schedule_minutes if schedule_minutes > 0 else 60
        params["scheduled_for"] = datetime.now() + timedelta(minutes=minutes)

    response = client.posts.create(**params)
    post = response.post

    username = account.username or account.displayName or account.field_id
    media_info = (
        f" with {len(params.get('media_items', []))} media file(s)"
        if params.get("media_items")
        else ""
    )

    post_id = post.field_id if post else "N/A"
    if is_draft:
        return f"DRAFT: Post saved for {platform} (@{username}){media_info}\nPost ID: {post_id}\nStatus: draft"
    elif publish_now:
        return f"SUCCESS: Published to {platform} (@{username}){media_info}\nPost ID: {post_id}"
    else:
        scheduled = params["scheduled_for"].strftime("%Y-%m-%d %H:%M")
        return f"SUCCESS: Scheduled for {platform} (@{username}){media_info}\nPost ID: {post_id}\nScheduled: {scheduled}"


@mcp.tool()
def posts_publish_now(content: str, platform: str, media_urls: str = "") -> str:
    """Publish a post immediately.

    Publish a post immediately to a platform. The post goes live right away.
    Use this when user explicitly wants to publish NOW, not schedule for later.

    Args:
        content: The post text/content (required)
        platform: Target platform: twitter, instagram, linkedin, tiktok, bluesky, etc. (required)
        media_urls: Comma-separated URLs of media files to attach
    """
    return posts_create(
        content=content, platform=platform, publish_now=True, media_urls=media_urls
    )


@mcp.tool()
def posts_cross_post(
    content: str,
    platforms: str,
    is_draft: bool = False,
    publish_now: bool = False,
    media_urls: str = "",
) -> str:
    """Post the same content to multiple platforms.

    Post the same content to multiple platforms at once.

    DRAFT MODE (is_draft=True): Posts are saved but NOT published.
    IMMEDIATE MODE (publish_now=True): Posts go live IMMEDIATELY on all platforms.
    SCHEDULED MODE (default): Posts are scheduled for 1 hour from now.

    Args:
        content: The post text/content (required)
        platforms: Comma-separated list of platforms (e.g., 'twitter,linkedin,bluesky') (required)
        is_draft: Set to True to save as DRAFT (not published)
        publish_now: Set to True to publish IMMEDIATELY to all platforms
        media_urls: Comma-separated URLs of media files to attach
    """
    client = _get_client()

    target_platforms = [p.strip().lower() for p in platforms.split(",")]
    accounts_response = client.accounts.list()
    accounts = accounts_response.accounts or []

    platform_targets = []
    not_found = []

    for platform in target_platforms:
        matching = [a for a in accounts if a.platform and a.platform.lower() == platform]
        if matching:
            platform_targets.append(
                {
                    "platform": matching[0].platform,
                    "accountId": matching[0].field_id,
                }
            )
        else:
            not_found.append(platform)

    if not platform_targets:
        available = list({a.platform for a in accounts if a.platform})
        return f"No matching accounts found. Available: {', '.join(available)}"

    params: dict[str, Any] = {
        "content": content,
        "platforms": platform_targets,
    }

    if media_urls:
        urls = [u.strip() for u in media_urls.split(",") if u.strip()]
        media_items = []
        for url in urls:
            media_type = _infer_media_type(url)
            media_items.append({"type": media_type, "url": url})
        params["media_items"] = media_items

    if is_draft:
        params["is_draft"] = True
    elif publish_now:
        params["publish_now"] = True
    else:
        params["scheduled_for"] = datetime.now() + timedelta(hours=1)

    response = client.posts.create(**params)
    post = response.post

    posted_to = [t["platform"] for t in platform_targets]
    media_info = (
        f" with {len(params.get('media_items', []))} media file(s)"
        if params.get("media_items")
        else ""
    )

    post_id = post.field_id if post else "N/A"
    if is_draft:
        result = f"DRAFT: Post saved for: {', '.join(posted_to)}{media_info}\nPost ID: {post_id}\nStatus: draft"
    else:
        result = f"SUCCESS: {'Published' if publish_now else 'Scheduled'} to: {', '.join(posted_to)}{media_info}\nPost ID: {post_id}"

    if not_found:
        result += f"\nWARNING: Accounts not found for: {', '.join(not_found)}"

    return result


@mcp.tool()
def posts_update(
    post_id: str,
    content: str = "",
    scheduled_for: str = "",
    title: str = "",
) -> str:
    """Update an existing post.

    Update an existing post. Only draft, scheduled, and failed posts can be updated.
    Published posts cannot be modified.

    Args:
        post_id: The post ID to update (required)
        content: New content (leave empty to keep current)
        scheduled_for: New schedule time as ISO string (leave empty to keep current)
        title: New title (leave empty to keep current)
    """
    client = _get_client()

    params = {}
    if content:
        params["content"] = content
    if scheduled_for:
        params["scheduled_for"] = scheduled_for
    if title:
        params["title"] = title

    if not params:
        return "No changes specified. Provide at least one field to update."

    response = client.posts.update(post_id, **params)
    post = response.post

    post_id_str = post.field_id if post else "N/A"
    status = post.status if post else "N/A"
    return f"Post updated!\nID: {post_id_str}\nStatus: {status}"


@mcp.tool()
def posts_delete(post_id: str) -> str:
    """Delete a post.

    Delete a post by ID. Published posts cannot be deleted.

    Args:
        post_id: The post ID to delete (required)
    """
    client = _get_client()
    client.posts.delete(post_id)
    return f"Post {post_id} deleted"


@mcp.tool()
def posts_retry(post_id: str) -> str:
    """Retry a failed post.

    Retry publishing a failed post. Only works on posts with 'failed' status.

    Args:
        post_id: The ID of the failed post to retry (required)
    """
    client = _get_client()

    try:
        post_response = client.posts.get(post_id)
        post = post_response.post
        if not post:
            return f"ERROR: Post {post_id} not found"
        if post.status != PostStatus.FAILED:
            return f"WARNING: Post {post_id} is not in failed status (current: {post.status})"
    except Exception as e:
        return f"ERROR: Could not find post {post_id}: {e}"

    try:
        client.posts.retry(post_id)
        return f"SUCCESS: Post {post_id} has been queued for retry"
    except Exception as e:
        return f"ERROR: Failed to retry post: {e}"


@mcp.tool()
def posts_list_failed(limit: int = 10) -> str:
    """List all failed posts.

    List all failed posts that can be retried.

    Args:
        limit: Maximum number of posts to return. Default: 10
    """
    client = _get_client()
    response = client.posts.list(status=PostStatus.FAILED, limit=limit)
    posts = response.posts or []

    if not posts:
        return "No failed posts found."

    lines = [f"Found {len(posts)} failed post(s):\n"]
    for post in posts:
        content = post.content or ""
        content_preview = content[:50] + "..." if len(content) > 50 else content
        platforms = ", ".join(t.platform or "?" for t in (post.platforms or []))
        error = post.metadata.get("error", "Unknown error") if post.metadata else "Unknown error"
        lines.append(f"- {content_preview}")
        lines.append(f"  Platforms: {platforms} | ID: {post.field_id}")
        lines.append(f"  Error: {error}")
        lines.append("")

    return "\n".join(lines)


@mcp.tool()
def posts_retry_all_failed() -> str:
    """Retry all failed posts.

    Retry all failed posts at once.
    """
    client = _get_client()
    response = client.posts.list(status=PostStatus.FAILED, limit=50)
    posts = response.posts or []

    if not posts:
        return "No failed posts to retry."

    results = []
    success_count = 0
    fail_count = 0

    for post in posts:
        try:
            client.posts.retry(post.field_id)
            success_count += 1
        except Exception as e:
            fail_count += 1
            results.append(f"ERROR {post.field_id}: {e}")

    summary = f"SUCCESS: Retried {success_count} post(s)"
    if fail_count > 0:
        summary += f"\nERROR: Failed to retry {fail_count} post(s)"
        summary += "\n" + "\n".join(results)

    return summary


# ============================================================================
# MEDIA UPLOAD
# ============================================================================


@mcp.tool()
def media_generate_upload_link() -> str:
    """Generate an upload URL for media files.

    Generate a unique upload URL for the user to upload files via browser.

    Use this when the user wants to include images or videos in their post.
    The flow is:
    1. Call this tool to get an upload URL
    2. Ask the user to open the URL in their browser
    3. User uploads files through the web interface
    4. Call media_check_upload_status to get the uploaded file URLs
    5. Use those URLs when creating the post with posts_create
    """
    client = _get_client()

    try:
        response = client.media.generate_upload_token()

        upload_url = str(response.uploadUrl) if response.uploadUrl else ""
        token = response.token or ""
        expires_at = str(response.expiresAt) if response.expiresAt else ""

        return f"""Upload link generated!

**Open this link in your browser to upload files:**
{upload_url}

Token: {token}
Expires: {expires_at}

Once you've uploaded your files, let me know and I'll check the status to get the URLs."""

    except Exception as e:
        return f"ERROR: Failed to generate upload link: {e}"


@mcp.tool()
def media_check_upload_status(token: str) -> str:
    """Check upload status and get file URLs.

    Check the status of an upload token and get uploaded file URLs.
    Use this after the user has uploaded files through the browser upload page.

    Returns: pending (waiting for upload), completed (files ready), or expired (token expired).

    Args:
        token: The upload token from media_generate_upload_link (required)
    """
    client = _get_client()

    try:
        response = client.media.check_upload_token(token)

        status = response.status.value if response.status else "unknown"
        files = response.files or []

        if status == "pending":
            return f"""Upload pending

The user hasn't uploaded files yet. Please wait for them to complete the upload in their browser.

Token: {token}"""

        elif status == "expired":
            return """Upload link expired

The upload link has expired. Use media_generate_upload_link to create a new one."""

        elif status == "completed":
            if not files:
                return "Upload completed but no files were found."

            lines = [f"Upload completed! {len(files)} file(s) uploaded:\n"]
            media_urls = []

            for f in files:
                url = str(f.url) if f.url else ""
                media_urls.append(url)
                lines.append(f"- {f.filename or 'unknown'}")
                lines.append(f"  Type: {f.type.value if f.type else 'N/A'}")
                lines.append(f"  URL: {url}")
                lines.append(f"  Size: {(f.size or 0) / 1024:.1f} KB")
                lines.append("")

            lines.append(
                "\nYou can now create a post with these media URLs using posts_create with the media_urls parameter."
            )
            lines.append(f"\nMedia URLs: {','.join(media_urls)}")

            return "\n".join(lines)

        else:
            return f"Unknown status: {status}"

    except Exception as e:
        return f"ERROR: Failed to check upload status: {e}"


# ============================================================================
# DOCS
# ============================================================================


def _get_docs_content() -> str:
    """Fetch and cache documentation content."""
    cache_key = "docs"

    # Check cache
    if cache_key in _docs_cache:
        content, cached_at = _docs_cache[cache_key]
        if datetime.now() - cached_at < timedelta(hours=_CACHE_TTL_HOURS):
            return content

    # Fetch fresh content
    try:
        response = httpx.get(_DOCS_URL, timeout=30.0)
        response.raise_for_status()
        content = response.text
        _docs_cache[cache_key] = (content, datetime.now())
        return content
    except Exception as e:
        # Return cached content if available, even if expired
        if cache_key in _docs_cache:
            return _docs_cache[cache_key][0]
        raise RuntimeError(f"Failed to fetch documentation: {e}") from e


def _search_docs(content: str, query: str, max_results: int = 5) -> list[dict[str, str]]:
    """Search documentation content for relevant sections."""
    results: list[dict[str, str]] = []
    query_lower = query.lower()
    query_terms = query_lower.split()

    # Split content into sections (by markdown headers)
    sections = re.split(r'\n(?=#{1,3} )', content)

    scored_sections: list[tuple[int, str, str]] = []

    for section in sections:
        if not section.strip():
            continue

        section_lower = section.lower()

        # Calculate relevance score
        score = 0

        # Exact phrase match (highest priority)
        if query_lower in section_lower:
            score += 100

        # Individual term matches
        for term in query_terms:
            if term in section_lower:
                score += 10
                # Bonus for term in header
                first_line = section.split('\n')[0].lower()
                if term in first_line:
                    score += 20

        if score > 0:
            # Extract title from first line
            lines = section.strip().split('\n')
            title = lines[0].lstrip('#').strip() if lines else "Untitled"
            scored_sections.append((score, title, section.strip()))

    # Sort by score and take top results
    scored_sections.sort(key=lambda x: x[0], reverse=True)

    for score, title, section_text in scored_sections[:max_results]:
        # Truncate long sections
        if len(section_text) > 1500:
            section_text = section_text[:1500] + "\n...(truncated)"

        results.append({
            "title": title,
            "content": section_text,
            "relevance": str(score),
        })

    return results


@mcp.tool()
def docs_search(query: str) -> str:
    """Search the Late API documentation.

    Search across the Late API documentation to find relevant information,
    code examples, API references, and guides.

    Use this tool when you need to answer questions about Late, find specific
    documentation, understand how features work, or locate implementation details.

    Args:
        query: Search query (e.g., 'webhooks', 'create post', 'authentication') (required)
    """
    try:
        content = _get_docs_content()
        results = _search_docs(content, query)

        if not results:
            return f"No documentation found for '{query}'. Try different search terms."

        lines = [f"Found {len(results)} relevant section(s) for '{query}':\n"]

        for i, result in enumerate(results, 1):
            lines.append(f"--- Result {i}: {result['title']} ---")
            lines.append(result["content"])
            lines.append("")

        return "\n".join(lines)

    except Exception as e:
        return f"ERROR: Failed to search documentation: {e}"


# ============================================================================
# TWITTER THREADS
# ============================================================================


@mcp.tool()
def twitter_create_thread(
    thread_items: str,
    account_id: str = "",
    is_draft: bool = False,
    publish_now: bool = False,
    schedule_minutes: int = 60,
    timezone_name: str = "UTC",
) -> str:
    """Create a Twitter thread (sequence of connected tweets).

    Args:
        thread_items: Newline-separated list of tweet contents (one per line)
        account_id: Twitter account ID (if empty, uses first connected account)
        is_draft: Save as draft (not published, not scheduled)
        publish_now: Publish immediately (overrides schedule_minutes)
        schedule_minutes: Minutes from now to schedule (default: 60)
        timezone_name: IANA timezone name for scheduling (default: UTC)

    Returns:
        Success message with post ID and details
    """
    client = _get_client()

    tweets = [t.strip() for t in thread_items.split("\n") if t.strip()]

    error = _validate_tweet_texts(tweets)
    if error:
        return error

    accounts_response = client.accounts.list()
    accounts = accounts_response.accounts or []

    if not account_id:
        twitter_accounts = [a for a in accounts if a.platform == "twitter"]

        if not twitter_accounts:
            return "ERROR: No Twitter account connected. Connect at https://getlate.dev"

        account = twitter_accounts[0]
    else:
        matching = [a for a in accounts if a.field_id == account_id]

        if not matching:
            available_ids = [a.field_id for a in accounts if a.field_id]
            return f"ERROR: Account '{account_id}' not found. Available IDs: {', '.join(available_ids)}"

        account = matching[0]

        if account.platform != "twitter":
            return f"ERROR: Account '{account_id}' is a {account.platform} account, not Twitter. Use the correct account or omit account_id to use the first Twitter account."

    thread_items_data = [ThreadItem(content=tweet) for tweet in tweets]
    platform_data = _model_dump(TwitterPlatformData(threadItems=thread_items_data))

    params: dict[str, Any] = {
        "content": tweets[0],
        "platforms": [
            {
                "platform": account.platform,
                "accountId": account.field_id,
                "platformSpecificData": platform_data,
            }
        ],
    }

    if is_draft:
        params["is_draft"] = True
    elif publish_now:
        params["publish_now"] = True
    else:
        tz_info = _get_timezone(timezone_name)
        if not tz_info:
            return f"ERROR: Invalid timezone '{timezone_name}'"
        tz, tz_name = tz_info
        params["scheduled_for"] = datetime.now(tz) + timedelta(
            minutes=schedule_minutes
        )
        params["timezone"] = tz_name

    response = client.posts.create(**params)
    post = response.post

    username = account.username or account.displayName or account.field_id
    post_id = post.field_id if post else "N/A"

    if is_draft:
        return f"DRAFT: Thread saved for Twitter (@{username})\nTweets: {len(tweets)}\nPost ID: {post_id}\nStatus: draft"
    elif publish_now:
        return f"SUCCESS: Thread published to Twitter (@{username})\nTweets: {len(tweets)}\nPost ID: {post_id}"
    else:
        scheduled = params["scheduled_for"].isoformat(timespec="minutes")
        return f"SUCCESS: Thread scheduled for Twitter (@{username})\nTweets: {len(tweets)}\nPost ID: {post_id}\nScheduled: {scheduled}"


@mcp.tool()
def twitter_create_thread_with_media(
    thread_data: str,
    account_id: str = "",
    is_draft: bool = False,
    publish_now: bool = False,
    schedule_minutes: int = 60,
    timezone_name: str = "UTC",
) -> str:
    """Create a Twitter thread with media support.

    Args:
        thread_data: JSON array of thread items with optional media URLs
                    Format: [{"content": "tweet text", "media_urls": ["url1", "url2"]}, ...]
        account_id: Twitter account ID (if empty, uses first connected account)
        is_draft: Save as draft
        publish_now: Publish immediately
        schedule_minutes: Minutes from now to schedule
        timezone_name: IANA timezone name for scheduling (default: UTC)

    Returns:
        Success message with post ID and details
    """
    import json

    client = _get_client()

    try:
        items = json.loads(thread_data)
    except json.JSONDecodeError:
        return "ERROR: Invalid JSON format for thread_data"

    if not isinstance(items, list):
        return "ERROR: thread_data must be a JSON array"

    error = _validate_thread_items(items)
    if error:
        return error

    accounts_response = client.accounts.list()
    accounts = accounts_response.accounts or []

    if not account_id:
        twitter_accounts = [a for a in accounts if a.platform == "twitter"]

        if not twitter_accounts:
            return "ERROR: No Twitter account connected. Connect at https://getlate.dev"

        account = twitter_accounts[0]
    else:
        matching = [a for a in accounts if a.field_id == account_id]

        if not matching:
            available_ids = [a.field_id for a in accounts if a.field_id]
            return f"ERROR: Account '{account_id}' not found. Available IDs: {', '.join(available_ids)}"

        account = matching[0]

        if account.platform != "twitter":
            return f"ERROR: Account '{account_id}' is a {account.platform} account, not Twitter. Use the correct account or omit account_id to use the first Twitter account."

    thread_items_list = []
    for item in items:
        media_items = None
        if "media_urls" in item and item["media_urls"]:
            media_items = []
            for url in item["media_urls"]:
                media_type = _infer_media_type(url)
                media_items.append({"type": media_type, "url": url})

        if media_items:
            thread_items_list.append(
                ThreadItem(content=item["content"], mediaItems=media_items)
            )
        else:
            thread_items_list.append(ThreadItem(content=item["content"]))

    platform_data = _model_dump(TwitterPlatformData(threadItems=thread_items_list))

    params: dict[str, Any] = {
        "content": items[0]["content"],
        "platforms": [
            {
                "platform": account.platform,
                "accountId": account.field_id,
                "platformSpecificData": platform_data,
            }
        ],
    }

    if is_draft:
        params["is_draft"] = True
    elif publish_now:
        params["publish_now"] = True
    else:
        tz_info = _get_timezone(timezone_name)
        if not tz_info:
            return f"ERROR: Invalid timezone '{timezone_name}'"
        tz, tz_name = tz_info
        params["scheduled_for"] = datetime.now(tz) + timedelta(
            minutes=schedule_minutes
        )
        params["timezone"] = tz_name

    response = client.posts.create(**params)
    post = response.post

    username = account.username or account.displayName or account.field_id
    post_id = post.field_id if post else "N/A"

    total_media = sum(len(item.get("media_urls", [])) for item in items)

    if is_draft:
        return f"DRAFT: Thread saved for Twitter (@{username})\nTweets: {len(items)}\nMedia: {total_media} files\nPost ID: {post_id}\nStatus: draft"
    elif publish_now:
        return f"SUCCESS: Thread published to Twitter (@{username})\nTweets: {len(items)}\nMedia: {total_media} files\nPost ID: {post_id}"
    else:
        scheduled = params["scheduled_for"].isoformat(timespec="minutes")
        return f"SUCCESS: Thread scheduled for Twitter (@{username})\nTweets: {len(items)}\nMedia: {total_media} files\nPost ID: {post_id}\nScheduled: {scheduled}"


@mcp.tool()
def twitter_get_thread(post_id: str) -> str:
    """Get details of a Twitter thread post.

    Args:
        post_id: The post ID to retrieve

    Returns:
        Detailed thread information with all tweets
    """
    client = _get_client()

    try:
        response = client.posts.get(post_id)
        post = response.post
        if not post:
            return f"ERROR: Post {post_id} not found"

        lines = [
            f"Thread Post ID: {post.field_id}",
            f"Status: {post.status.value if post.status else 'unknown'}",
            "",
        ]

        if post.scheduledFor:
            lines.append(f"Scheduled for: {post.scheduledFor}")

        twitter_platform, twitter_data = _get_twitter_platform_data(post)
        if twitter_platform and twitter_platform.publishedAt:
            lines.append(f"Published at: {twitter_platform.publishedAt}")

        lines.append("")

        thread_items = []
        if twitter_data:
            thread_items = twitter_data.threadItems or []

        if thread_items:
            lines.append(f"Thread ({len(thread_items)} tweets):")
            for i, item in enumerate(thread_items, 1):
                content = item.content or ""
                preview = content[:100] + "..." if len(content) > 100 else content
                lines.append(f"\n{i}. {preview}")

                media_items = item.mediaItems or []
                if media_items:
                    lines.append(f"   Media: {len(media_items)} file(s)")

        return "\n".join(lines)

    except Exception as e:
        return f"ERROR: Error getting thread: {e}"


@mcp.tool()
def twitter_list_threads(
    status_filter: str = "",
    limit: int = 10,
) -> str:
    """List Twitter thread posts.

    Args:
        status_filter: Filter by status (draft, scheduled, published, failed)
        limit: Maximum number of posts to return

    Returns:
        List of Twitter thread posts with details
    """
    client = _get_client()

    if status_filter:
        response = client.posts.list(limit=limit, status=PostStatus(status_filter))
    else:
        response = client.posts.list(limit=limit)

    posts = response.posts or []

    if not posts:
        return f"No Twitter threads found{f' with status {status_filter}' if status_filter else ''}."

    thread_posts = []
    for post in posts:
        twitter_platform, twitter_data = _get_twitter_platform_data(post)
        is_thread = False
        if twitter_platform and twitter_data:
            thread_items = twitter_data.threadItems or []
            if thread_items:
                is_thread = True
                thread_posts.append(post)

    if not thread_posts:
        return f"No Twitter threads found{f' with status {status_filter}' if status_filter else ''}."

    lines = [f"Found {len(thread_posts)} Twitter thread(s):\n"]

    for post in thread_posts:
        content = post.content or ""
        content_preview = content[:50] + "..." if len(content) > 50 else content
        status_str = post.status.value if post.status else "unknown"

        _, twitter_data = _get_twitter_platform_data(post)
        tweet_count = 0
        if twitter_data:
            thread_items = twitter_data.threadItems or []
            tweet_count = len(thread_items)

        lines.append(f"- [{status_str}] {tweet_count} tweets: {content_preview}")
        lines.append(f"  ID: {post.field_id}")
        if post.scheduledFor:
            lines.append(f"  Scheduled: {post.scheduledFor}")
        lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
