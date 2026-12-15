"""MCP host for the bundled, read-only document comparison tool."""

import hashlib
import logging
import os
from pathlib import Path
import sys
import sysconfig
from collections.abc import Awaitable, Callable

import anyio
from pydantic import BaseModel, ConfigDict

from .mcp_research_worker import Comparison, MatchRows, TOOL_NAME

WORKER = Path(__file__).with_name("mcp_research_worker.py").resolve()
PROTOCOL = "2026-07-28"

# The transport exception format can include raw message fragments. Keep
# diagnostics on the bounded, payload-free run status surface.
_sdk_logger = logging.getLogger("mcp")
_sdk_logger.addHandler(logging.NullHandler())
_sdk_logger.propagate = False


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rows: MatchRows


class McpFailure(RuntimeError):
    """Fixed status code only. Server diagnostics are never passed to the caller."""


def worker_fingerprint():
    try:
        return hashlib.sha256(WORKER.read_bytes()).hexdigest()
    except OSError:
        raise McpFailure("mcp_disconnected") from None


def worker_command():
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        # Windows venv's redirector can create its child before the SDK has
        # attached the launcher to its Job Object. Launch the real CPython
        # process with the current environment's locked package directory.
        bootstrap = ("import runpy, site, sys; script, packages = sys.argv[1:]; "
                     "site.addsitedir(packages); sys.argv = [script]; "
                     "runpy.run_path(script, run_name='__main__')")
        return sys._base_executable, ["-I", "-B", "-S", "-c", bootstrap, str(WORKER), sysconfig.get_path("purelib")]
    return sys.executable, ["-I", "-B", str(WORKER)]


def validate_result(result, rows):
    if result.is_error or result.structured_content is None:
        raise McpFailure("mcp_tool_failed")
    try:
        # Only structured numeric data is admitted. Content blocks are ignored.
        comparison = Comparison.model_validate(result.structured_content)
    except ValueError:
        raise McpFailure("mcp_invalid_result") from None
    size = len(rows)
    if sorted(comparison.order) != list(range(size)):
        raise McpFailure("mcp_invalid_result")
    matches = [set(row) for row in rows]
    if comparison.shared != sorted(set.intersection(*matches)):
        raise McpFailure("mcp_invalid_result")
    weights = [(-len(matches[index]), index) for index in comparison.order]
    if weights != sorted(weights):
        raise McpFailure("mcp_invalid_result")
    return comparison.model_dump()


async def _ignore_message(_message):
    # The SDK normally logs incoming messages on some error paths.
    pass


async def call(tool, arguments, fingerprint, authorize: Callable[[], Awaitable[None]], scratch: Path):
    if tool != TOOL_NAME or fingerprint != worker_fingerprint():
        raise McpFailure("mcp_unapproved")
    try:
        data = Arguments.model_validate(arguments)
    except ValueError:
        raise McpFailure("mcp_invalid_arguments") from None

    await authorize()
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import DEFAULT_INHERITED_ENV_VARS, stdio_client

    environment = {key: "" for key in DEFAULT_INHERITED_ENV_VARS if key.upper() not in {"SYSTEMROOT", "SYSTEMDRIVE"}}
    environment.update(TEMP=str(scratch), TMP=str(scratch))
    command, args = worker_command()
    params = StdioServerParameters(
        command=command,
        args=args,
        env=environment,
        cwd=scratch,
    )
    try:
        # MCP owns process termination, including task cancellation. The worker
        # is bundled code. This transport grants no isolation for arbitrary programs.
        with anyio.fail_after(10), open(os.devnull, "w") as stderr:
            async with Client(
                stdio_client(params, errlog=stderr),
                mode=PROTOCOL, cache=None, read_timeout_seconds=6,
                message_handler=_ignore_message, input_required_max_rounds=0,
            ) as client:
                await authorize()
                listing = await client.list_tools()
                if client.protocol_version != PROTOCOL or listing.next_cursor or len(listing.tools) != 1:
                    raise McpFailure("mcp_contract_changed")
                offered = listing.tools[0]
                required = Arguments.model_json_schema()
                required["title"] = "compareArguments"
                required.pop("additionalProperties")  # The host still forbids extra arguments.
                if (offered.name != TOOL_NAME or offered.input_schema != required
                        or offered.output_schema not in (None, Comparison.model_json_schema())):
                    raise McpFailure("mcp_contract_changed")
                await authorize()
                result = await client.call_tool(tool, data.model_dump())
                return validate_result(result, data.rows)
    except TimeoutError:
        raise McpFailure("mcp_timeout") from None
    except McpFailure:
        raise
    except Exception as error:
        # A task group can wrap the original, safe authorization error.
        while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
            error = error.exceptions[0]
        if isinstance(error, McpFailure):
            raise error from None
        if isinstance(error, TimeoutError) or getattr(error, "code", None) in {-32001, 408}:
            raise McpFailure("mcp_timeout") from None
        # Avoid serializing arbitrary server diagnostics.
        raise McpFailure("mcp_disconnected") from None
