# GetLate MCP Server - Twitter Thread Extension

An extended MCP server for GetLate API, adding Twitter thread scheduling capabilities to base `late-mcp` server.

## Setup

### Using uvx (Recommended for Claude Desktop)

#### For Published Package

```json
{
  "mcpServers": {
    "late-extended": {
      "command": "uvx",
      "args": ["--from", "getlate-mcp", "getlate-mcp"],
      "env": {
        "LATE_API_KEY": "your_api_key_here"
      }
    }
  }
}
```

#### For Local Development

```json
{
  "mcpServers": {
    "late-extended": {
      "command": "uv",
      "args": ["run", "--directory", "/home/lio/g/getlate", "python", "server.py"],
      "env": {
        "LATE_API_KEY": "your_api_key_here"
      }
    }
  }
}
```

**Note**: Update `/home/lio/g/getlate` to your actual path.

### Alternative: Using Virtual Environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install late-sdk[mcp]
python server.py
```

### Configuration

Set your GetLate API key as an environment variable:

```bash
export LATE_API_KEY="your_api_key_here"
```

## Architecture

This server follows the same architecture and patterns as the official `late-mcp` server:

- **FastMCP Framework**: Uses `mcp.server.fastmcp` for MCP protocol implementation
- **Tool-based**: All functions exposed as MCP tools with `@mcp.tool()` decorator
- **Platform-agnostic Foundation**: Built to easily extend to other social platforms
- **Type Safety**: Uses Late SDK's type-safe models (Platform, PostStatus, TwitterPlatformData, ThreadItem)

### Tools Available

#### Twitter Thread Tools
- `twitter_create_thread` - Schedule Twitter threads with text-only tweets
- `twitter_create_thread_with_media` - Schedule Twitter threads with media support
- `twitter_get_thread` - Get details of a Twitter thread post
- `twitter_list_threads` - List Twitter thread posts with filtering

**Account Selection:** All thread tools accept an optional `account_id` parameter to specify which Twitter account to use. If omitted, the first connected Twitter account is used. The server validates that the specified account is a Twitter account before creating the thread.

### Extending to Other Platforms

The architecture is designed for easy expansion. To add a new platform:

```python
from late.models._generated.models import InstagramPlatformData, ThreadItem
from late import MediaType

@mcp.tool()
def instagram_create_story(media_url: str, account_id: str = ""):
    """Create an Instagram story."""
    client = _get_client()
    
    # Find Instagram account (similar to twitter_create_thread)
    # ...
    
    # Use InstagramPlatformData with story-specific fields
    params = {
        "content": "",
        "platforms": [{
            "platform": account.platform,
            "accountId": account.field_id,
            "platformSpecificData": InstagramPlatformData(
                storyMedia=[ThreadItem(mediaItems=[{
                    "type": MediaType.IMAGE,
                    "url": media_url
                }])
            )
        }]
    }
    
    response = client.posts.create(**params)
    # ...
```

## Example Usage

### Create a simple thread

```
twitter_create_thread(
    thread_items: "1/ Starting a thread about API design\n2/ First, always use proper HTTP methods...\n3/ Second, version your APIs from day one...",
    schedule_minutes: 60
)
```

### Create a thread with media

```
twitter_create_thread_with_media(
    thread_data: '[{"content": "Check out this photo!", "media_urls": ["https://example.com/image.jpg"]}, {"content": "More details here..."}]',
    schedule_minutes: 120
)
```

### List threads

```
twitter_list_threads(status_filter: "scheduled", limit: 20)
```

## Files

- `server.py` - Main MCP server with Twitter thread tools
- `pyproject.toml` - Project configuration with uv support
- `requirements.txt` - Python dependencies
- `README.md` - This file

## License

MIT
