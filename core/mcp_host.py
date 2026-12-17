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

from .mcp_packaged import verified_worker
from .mcp_research_worker import Comparison, MatchRows, TOOL_NAME

WORKER = Path(__file__).with_name("mcp_research_worker.py").resolve()
PROTOCOL = "2026-07-28"
_EXPERIMENT_FLAG = "WILEYAI_N07_RUST_MCP_SHA256"
_INSTALLED_TRIAL_FLAG = "WILEYAI_PACKAGED_MCP_RUST"
_RUST_WORKER = (Path(__file__).resolve().parents[1] / "experiments" / "rust-core"
                / "mcp" / "target" / "release" / "wiley-mcp-research.exe")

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


class _WorkerDisconnected(McpFailure):
    """Transport failure outside an authorization check."""


class _WorkerIncompatible(McpFailure):
    """The worker rejected the protocol or advertised a different tool contract."""


def _installed_trial():
    return (os.name == "nt" and os.environ.get("WILEYAI_PACKAGED") == "1"
            and os.environ.get("WILEYAI_TEST") == "1"
            and os.environ.get(_INSTALLED_TRIAL_FLAG) == "1")


def _experimental_command():
    expected = os.environ.get(_EXPERIMENT_FLAG, "").lower()
    if (os.name != "nt" or os.environ.get("WILEYAI_TEST") != "1"
            or os.environ.get("WILEYAI_PACKAGED") == "1"
            or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected)):
        return None
    try:
        with _RUST_WORKER.open("rb") as binary:
            if hashlib.file_digest(binary, "sha256").hexdigest() == expected:
                return str(_RUST_WORKER), []
    except OSError:
        pass
    return None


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

    async def exchange(command, args, stderr):
        params = StdioServerParameters(command=command, args=args, env=environment, cwd=scratch)
        authorizing = False

        async def verify():
            nonlocal authorizing
            authorizing = True
            await authorize()
            authorizing = False

        try:
            async with Client(
                stdio_client(params, errlog=stderr),
                mode=PROTOCOL, cache=None, read_timeout_seconds=6,
                message_handler=_ignore_message, input_required_max_rounds=0,
            ) as client:
                await verify()
                listing = await client.list_tools()
                if client.protocol_version != PROTOCOL or listing.next_cursor or len(listing.tools) != 1:
                    raise _WorkerIncompatible("mcp_contract_changed")
                offered = listing.tools[0]
                required = Arguments.model_json_schema()
                required["title"] = "compareArguments"
                required.pop("additionalProperties")  # The host still forbids extra arguments.
                if (offered.name != TOOL_NAME or offered.input_schema != required
                        or offered.output_schema not in (None, Comparison.model_json_schema())):
                    raise _WorkerIncompatible("mcp_contract_changed")
                await verify()
                result = await client.call_tool(tool, data.model_dump())
                return validate_result(result, data.rows)
        except Exception as error:
            while isinstance(error, ExceptionGroup) and len(error.exceptions) == 1:
                error = error.exceptions[0]
            if isinstance(error, McpFailure):
                raise error from None
            if isinstance(error, TimeoutError) or getattr(error, "code", None) in {-32001, 408}:
                raise McpFailure("mcp_timeout") from None
            if authorizing:
                raise McpFailure("mcp_disconnected") from None
            raise _WorkerDisconnected("mcp_disconnected") from None

    try:
        # Each context owns process reaping, including cancellation. A single
        # deadline covers both attempts, and only this read-only tool can fail over.
        with anyio.fail_after(10), open(os.devnull, "w") as stderr:
            if _installed_trial():
                with verified_worker(WORKER.parents[1], PROTOCOL) as installed:
                    if installed is not None:
                        try:
                            return await exchange(*installed, stderr)
                        except (_WorkerDisconnected, _WorkerIncompatible):
                            # Verify and close native transport before
                            # reconsidering access with the Python executor.
                            pass
                await authorize()
            experimental = _experimental_command()
            if experimental is not None:
                try:
                    return await exchange(*experimental, stderr)
                except _WorkerDisconnected:
                    await authorize()
            return await exchange(*worker_command(), stderr)
    except TimeoutError:
        raise McpFailure("mcp_timeout") from None
