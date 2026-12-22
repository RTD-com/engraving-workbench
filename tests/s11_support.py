"""Local in-process transport for S11 registered MCP tests."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from anyio import from_thread

from engraving.commands import Commands
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server


class ContourMcpMixin:
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.server = make_server(self.workspace)

    def tool(self, name, arguments, *, error=False):
        def dispatch(workspace, tool, args):
            data = json.dumps({"tool": tool, "arguments": args}).encode()
            # MCP invokes sync tools on a worker. Production IPC delivers the
            # request on the Qt thread; emulate that handoff in the test too.
            owner = SimpleNamespace(workspace=workspace, commands=self.c)
            return from_thread.run_sync(LocalCommandServer._execute, owner, data)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                result = await self.server.call_tool(name, arguments)
                return result.structured_content["error" if error else "result"]

        return asyncio.run(call())
