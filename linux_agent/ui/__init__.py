"""Local desktop UI backend for Linux Agent.

The UI layer is intentionally thin: it reuses MCPAgent/MCP tools, policy,
helpers and audit logging, and only adds session management, a local HTTP API
and a server-side approval queue.
"""

__version__ = "0.1.0"
