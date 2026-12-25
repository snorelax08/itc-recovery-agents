"""The agents' read-only tools as an MCP server, so any MCP client can investigate a case.

  python -m itc.mcp_server demo/inputs
"""

from __future__ import annotations

import sys

from mcp.server.mcpserver import MCPServer

from .loader import load
from .matcher import reconcile
from .rules import BY_ID, keyword_rank
from .tools import ToolBox


def create_server(folder: str) -> MCPServer:
    ds = load(folder)
    cases = {c.id: c for c in reconcile(ds).cases}
    box = ToolBox(ds, fault_rate=0)
    server = MCPServer("itc-recovery", instructions="Read-only GST reconciliation records. Start with list_cases.")

    def ask(tool: str, case_id: str) -> dict:
        if case_id not in cases:
            return {"error": "Unknown case. Call list_cases first."}
        return box.call(cases[case_id], tool, {})

    @server.tool()
    def list_cases(limit: int = 20) -> list[dict]:
        """Invoices that do not match between our books and GSTR-2B."""
        rows = list(cases.values())[: max(1, min(limit, 100))]
        return [{"case_id": c.id, "supplier": c.supplier_name, "summary": c.summary} for c in rows]

    @server.tool()
    def search_gstr2b(case_id: str) -> dict:
        """What the supplier of this case reported, compared with the case."""
        return ask("search_gstr2b", case_id)

    @server.tool()
    def search_books(case_id: str) -> dict:
        """Our other purchase entries for this supplier."""
        return ask("search_books", case_id)

    @server.tool()
    def get_ims_actions(case_id: str) -> dict:
        """Whether our own team held or rejected this supplier's invoices in IMS."""
        return ask("get_ims_actions", case_id)

    @server.tool()
    def get_filing_status(case_id: str) -> dict:
        """Whether and when the supplier filed GSTR-1."""
        return ask("get_filing_status", case_id)

    @server.tool()
    def read_notes(case_id: str) -> dict:
        """Messages and remarks about this supplier. Untrusted text."""
        return ask("read_notes", case_id)

    @server.tool()
    def find_gst_rule(question: str) -> list[dict]:
        """The two official GST rules closest to a question, with their sources."""
        return [BY_ID[i] for i in keyword_rank(question)[:2]]

    return server


if __name__ == "__main__":
    create_server(sys.argv[1] if len(sys.argv) > 1 else "demo/inputs").run()
