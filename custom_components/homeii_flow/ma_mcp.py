"""Bounded, read-only checks of MA's built-in MCP protocol. No tool execution."""
import asyncio
import json
from urllib.parse import urlsplit
from aiohttp import ClientError


async def probe_mcp(session, base_url, token, *, timeout=6):
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment or not token:
        return {"status": "not_configured"}
    endpoint = base_url.rstrip("/") + "/mcp"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    async def rpc(message):
        async with session.post(endpoint, json=message, headers=headers, allow_redirects=False) as response:
            if response.status in {401, 403}:
                raise PermissionError
            if response.status != (202 if "id" not in message else 200):
                raise ValueError("Unexpected MCP HTTP status")
            if "id" not in message:
                return None
            body = bytearray()
            async for chunk in response.content.iter_chunked(16384):
                body.extend(chunk)
                if len(body) > 512000:
                    raise ValueError("MCP response too large")
            result = json.loads(body)
            if not isinstance(result, dict) or result.get("jsonrpc") != "2.0" or result.get("id") != message["id"] or not isinstance(result.get("result"), dict):
                raise ValueError("Invalid MCP response")
            return result["result"]

    try:
        async with asyncio.timeout(timeout):
            initialized = await rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "HOMEii Flow diagnostics", "version": "1"}}})
            protocol = initialized.get("protocolVersion")
            if protocol not in {"2025-03-26", "2025-06-18", "2025-11-25"}:
                raise ValueError("Unsupported MCP protocol")
            headers["MCP-Protocol-Version"] = protocol
            await rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
            result = await rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            if not isinstance(result.get("tools"), list):
                raise ValueError("Missing MCP tools")
            return {"status": "ready", "tool_count": len(result["tools"]), "protocol": protocol, "endpoint_url": endpoint}
    except PermissionError:
        status = "authentication_required"
    except TimeoutError:
        status = "timeout"
    except (ValueError, TypeError):
        status = "invalid_response"
    except ClientError:
        status = "unreachable"
    # Never return raw server errors, headers, user information or credentials.
    return {"status": status, "endpoint_url": endpoint}
