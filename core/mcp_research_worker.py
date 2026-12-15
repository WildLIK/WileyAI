"""Bundled MCP server. Its only inputs are small integer match sets."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

TOOL_NAME = "compare_document_matches"
Term = Annotated[int, Field(ge=0, lt=12, strict=True)]
Matches = Annotated[list[Term], Field(min_length=1, max_length=12)]
MatchRows = Annotated[list[Matches], Field(min_length=1, max_length=5)]


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    order: list[Annotated[int, Field(ge=0, lt=5)]] = Field(min_length=1, max_length=5)
    shared: list[Term] = Field(max_length=12)


def serve():
    from mcp.server import MCPServer

    server = MCPServer("WileyAI Document Comparison")

    @server.tool(name=TOOL_NAME)
    def compare(rows: MatchRows) -> Comparison:
        """Order document matches by topic coverage and find terms common to all."""
        matches = [set(row) for row in rows]
        return Comparison(
            order=sorted(range(len(matches)), key=lambda index: (-len(matches[index]), index)),
            shared=sorted(set.intersection(*matches)),
        )

    server.run(transport="stdio")


if __name__ == "__main__":
    serve()
