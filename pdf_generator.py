"""
PDF Generator: WisiPay Report Generator
----------------------------------------
This module handles everything related to PDF report generation.
It is a completely separate module — it does NOT change Layer 1, Layer 2, or Layer 3.

It provides three main tools:
  1. should_offer_pdf()    — Decides if a PDF would be useful for this query/result.
  2. generate_pdf_report() — Builds and saves the actual PDF file.
  3. format_table_data()   — Prepares rows and column headers for the PDF table.
"""

import os
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

# ---------------------------------------------------------------------------
# Try to import ReportLab. If it is not installed, we show a clear error.
# ReportLab is the Python library we use to create PDF files.
# Install it with:  pip install reportlab
# ---------------------------------------------------------------------------
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        SimpleDocTemplate,
        Table,
        TableStyle,
        Paragraph,
        Spacer,
        HRFlowable,
    )
    from reportlab.lib.enums import TA_LEFT, TA_CENTER
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False


# ---------------------------------------------------------------------------
# Keywords that signal the user WANTS a list / report / export
# ---------------------------------------------------------------------------
_PDF_TRIGGER_PHRASES = [
    "all ", "show all", "list all", "give me all",
    "report", "export", "pdf", "table", "details",
    "summary", "transactions", "pending", "failed",
    "success", "timeout", "total", "every",
]

# Keywords that signal the user wants ONE item or a quick fact
_NO_PDF_PHRASES = [
    "what is", "explain", "how many", "count",
    "tell me one", "single", "one transaction",
]


# ---------------------------------------------------------------------------
# PUBLIC FUNCTION 1 — should_offer_pdf
# ---------------------------------------------------------------------------
def should_offer_pdf(user_query: str, retrieved_data: Dict[str, Any]) -> bool:
    """
    Function: should_offer_pdf
    --------------------------
    Why it exists: Decides whether it makes sense to offer the user a PDF report
                   for their query. This keeps the PDF prompt out of simple questions
                   like "How many success transactions are there?" or "What is F311?".

    Rules:
        PDF IS offered when:
          - The result contains 2 or more transaction records
          - OR the user's question contains report/export/list/all/details keywords

        PDF is NOT offered when:
          - Fewer than 2 records were returned (single lookup or count only)
          - The query contains phrases like "how many", "count", "what is", "explain"
          - ReportLab library is not installed

    Parameters:
        user_query      : The original plain-text question from the user.
        retrieved_data  : The full dict returned by Layer 2's retrieve_data().

    Returns:
        True  — offer PDF to the user
        False — skip the PDF prompt entirely
    """
    # If ReportLab is missing we cannot create PDFs, so never offer one
    if not REPORTLAB_AVAILABLE:
        return False

    query_lower = user_query.lower()

    # If the question clearly asks for one item or a count, skip PDF
    for phrase in _NO_PDF_PHRASES:
        if phrase in query_lower:
            return False

    # Count how many transaction rows are in the result
    transactions = retrieved_data.get("data", {}).get("transactions", [])
    txn_count = len(transactions)

    # If the user explicitly asked for a list/report/all, offer PDF even for 1 record
    for phrase in _PDF_TRIGGER_PHRASES:
        if phrase in query_lower:
            return True

    # For any result with 2 or more records, a table view adds clear value
    if txn_count >= 2:
        return True

    return False


# ---------------------------------------------------------------------------
# PUBLIC FUNCTION 2 — format_table_data
# ---------------------------------------------------------------------------
def format_table_data(retrieved_data: Dict[str, Any]) -> Tuple[List[str], List[List[str]]]:
    """
    Function: format_table_data
    ---------------------------
    Why it exists: Converts the nested JSON from Layer 2 into a flat table
                   (list of column headers + list of data rows) that ReportLab
                   can render as a proper PDF table.

    Column priority order (columns only appear if at least one row has data):
        TXN_ID, TIMESTAMP, INITIATOR, BENEFICIARY, AMOUNT, STATUS,
        ERROR_CODE, PROVIDER, RESP_CODE

    Parameters:
        retrieved_data : The full dict returned by Layer 2's retrieve_data().

    Returns:
        headers : List of column header strings  (e.g. ["TXN ID", "Status", ...])
        rows    : List of lists — each inner list is one row of cell values
    """
    # Pull the raw transaction list from Layer 2's output
    transactions: List[Dict[str, str]] = retrieved_data.get("data", {}).get("transactions", [])

    # Also pull provider_responses so we can enrich each row with RESP_CODE / PROVIDER
    provider_responses: List[Dict[str, str]] = retrieved_data.get("data", {}).get("provider_responses", [])

    # Build a fast lookup: TXN_ID → provider row
    prov_by_id: Dict[str, Dict[str, str]] = {}
    for p in provider_responses:
        tid = p.get("TXN_ID", "").upper()
        if tid:
            prov_by_id[tid] = p  # Keep the last provider entry for this TXN_ID

    # Define which log fields map to which column header label
    # Order matters — this is the left-to-right order in the PDF table
    field_map = [
        ("TXN_ID",      "TXN ID"),
        ("TIMESTAMP",   "Timestamp"),
        ("INITIATOR",   "Initiator"),
        ("BENEFICIARY", "Beneficiary"),
        ("AMOUNT",      "Amount"),
        ("STATUS",      "Status"),
        ("ERROR_CODE",  "Error Code"),
        ("PROVIDER",    "Provider"),
        ("RESP_CODE",   "Resp Code"),
    ]

    # Determine which columns actually have data (skip empty columns)
    active_fields = []
    for field, label in field_map:
        has_value = any(
            _get_field(txn, prov_by_id.get(txn.get("TXN_ID", "").upper(), {}), field)
            for txn in transactions
        )
        if has_value:
            active_fields.append((field, label))

    # Build the header row
    headers = [label for _, label in active_fields]

    # Build each data row
    rows = []
    for txn in transactions:
        tid = txn.get("TXN_ID", "").upper()
        prov = prov_by_id.get(tid, {})
        row = [_get_field(txn, prov, field) for field, _ in active_fields]
        rows.append(row)

    return headers, rows


def _get_field(txn: Dict[str, str], prov: Dict[str, str], field: str) -> str:
    """
    Helper: _get_field
    ------------------
    Returns the value of 'field' from txn first, then falls back to prov.
    Always returns a string (empty string if not found).
    """
    # Most fields live in the transaction row
    value = txn.get(field, "")
    # PROVIDER and RESP_CODE live in the provider_responses row
    if not value:
        value = prov.get(field, "")
    return str(value) if value else ""


# ---------------------------------------------------------------------------
# PUBLIC FUNCTION 3 — generate_pdf_report
# ---------------------------------------------------------------------------
def generate_pdf_report(
    user_query: str,
    retrieved_data: Dict[str, Any],
    output_path: str,
) -> str:
    """
    Function: generate_pdf_report
    ------------------------------
    Why it exists: Builds and saves a clean, professional PDF report using ReportLab.
                   The PDF contains:
                     - WisiPay branded header
                     - Report title derived from the user's question
                     - Generation date and time
                     - Short summary (record count, status breakdown)
                     - A table with all transaction details
                     - Auto-repeating table headers on each new page
                     - Bordered cells, alternating row shading

    Parameters:
        user_query     : The original user question (used as the report title).
        retrieved_data : Layer 2 output dict containing transactions and metadata.
        output_path    : Full file path where the PDF should be saved (e.g. "output/report.pdf").

    Returns:
        The absolute path to the saved PDF file as a string.
    """
    if not REPORTLAB_AVAILABLE:
        raise RuntimeError(
            "ReportLab is not installed. Run:  pip install reportlab"
        )

    # Make sure the output directory exists; create it if it doesn't
    output_dir = os.path.dirname(output_path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)

    # ------------------------------------------------------------------
    # Prepare data for the table
    # ------------------------------------------------------------------
    headers, rows = format_table_data(retrieved_data)

    txn_count = retrieved_data.get("matched_txn_count", len(rows))
    transactions = retrieved_data.get("data", {}).get("transactions", [])

    # Build a quick status breakdown for the summary line
    status_counts: Dict[str, int] = {}
    for txn in transactions:
        s = txn.get("STATUS", "UNKNOWN")
        status_counts[s] = status_counts.get(s, 0) + 1
    status_summary = ", ".join(f"{s}: {c}" for s, c in sorted(status_counts.items()))

    # ------------------------------------------------------------------
    # Determine page orientation — use landscape for many columns
    # ------------------------------------------------------------------
    page_size = landscape(A4) if len(headers) > 6 else A4
    doc = SimpleDocTemplate(
        output_path,
        pagesize=page_size,
        rightMargin=1.5 * cm,
        leftMargin=1.5 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
    )

    # ------------------------------------------------------------------
    # Define text styles
    # ------------------------------------------------------------------
    styles = getSampleStyleSheet()

    brand_style = ParagraphStyle(
        "Brand",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#6B7280"),
        alignment=TA_CENTER,
        spaceAfter=2,
    )
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontSize=18,
        textColor=colors.HexColor("#1E3A5F"),
        alignment=TA_CENTER,
        spaceAfter=4,
        fontName="Helvetica-Bold",
    )
    meta_style = ParagraphStyle(
        "Meta",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#6B7280"),
        alignment=TA_CENTER,
        spaceAfter=2,
    )
    summary_style = ParagraphStyle(
        "Summary",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#374151"),
        alignment=TA_LEFT,
        spaceAfter=6,
        leftIndent=4,
    )

    # ------------------------------------------------------------------
    # Build the content (Flowables) — items stacked top to bottom
    # ------------------------------------------------------------------
    story = []

    # Brand line
    story.append(Paragraph("WisiPay AI Transaction Assistant", brand_style))

    # Report title — cleaned-up version of the user's question
    clean_title = _make_title(user_query)
    story.append(Paragraph(clean_title, title_style))

    # Generation timestamp
    gen_time = datetime.now().strftime("%d %B %Y, %I:%M %p")
    story.append(Paragraph(f"Generated: {gen_time}", meta_style))

    # Horizontal rule (a thin divider line)
    story.append(Spacer(1, 0.3 * cm))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#D1D5DB")))
    story.append(Spacer(1, 0.4 * cm))

    # Summary paragraph
    summary_parts = [f"<b>Total Records:</b> {txn_count}"]
    if status_summary:
        summary_parts.append(f"<b>Status Breakdown:</b> {status_summary}")
    story.append(Paragraph("  |  ".join(summary_parts), summary_style))
    story.append(Spacer(1, 0.5 * cm))

    # ------------------------------------------------------------------
    # Build the PDF table
    # ------------------------------------------------------------------
    if headers and rows:
        # Combine header + data rows; header row repeated on each new page
        table_data = [headers] + rows

        # Calculate an even column width that fills the page
        available_width = page_size[0] - 3 * cm  # page width minus left+right margins
        col_width = available_width / max(len(headers), 1)
        col_widths = [col_width] * len(headers)

        # Wrap long text inside cells using Paragraph so ReportLab auto-wraps
        cell_style = ParagraphStyle(
            "Cell",
            parent=styles["Normal"],
            fontSize=8,
            leading=11,
            wordWrap="CJK",
        )
        header_cell_style = ParagraphStyle(
            "HeaderCell",
            parent=styles["Normal"],
            fontSize=8,
            leading=11,
            fontName="Helvetica-Bold",
            textColor=colors.white,
        )

        # Convert every cell to a Paragraph for proper text wrapping
        formatted_table_data = []
        for row_idx, row in enumerate(table_data):
            fmt_row = []
            for cell in row:
                style = header_cell_style if row_idx == 0 else cell_style
                fmt_row.append(Paragraph(str(cell), style))
            formatted_table_data.append(fmt_row)

        table = Table(
            formatted_table_data,
            colWidths=col_widths,
            repeatRows=1,        # Repeat header row on every page
            hAlign="LEFT",
        )

        # Style the table — header background, borders, alternating row shading
        table_style_commands = [
            # Header row background (dark navy blue)
            ("BACKGROUND",  (0, 0), (-1, 0),  colors.HexColor("#1E3A5F")),
            ("TEXTCOLOR",   (0, 0), (-1, 0),  colors.white),
            ("FONTNAME",    (0, 0), (-1, 0),  "Helvetica-Bold"),
            ("FONTSIZE",    (0, 0), (-1, 0),  8),
            ("ALIGN",       (0, 0), (-1, 0),  "CENTER"),
            ("VALIGN",      (0, 0), (-1, -1), "MIDDLE"),
            # Cell padding
            ("TOPPADDING",  (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            # Grid border
            ("GRID",        (0, 0), (-1, -1), 0.5, colors.HexColor("#D1D5DB")),
            ("BOX",         (0, 0), (-1, -1), 1,   colors.HexColor("#1E3A5F")),
        ]

        # Add alternating row shading for readability
        for row_idx in range(1, len(table_data)):
            if row_idx % 2 == 0:
                table_style_commands.append(
                    ("BACKGROUND", (0, row_idx), (-1, row_idx), colors.HexColor("#F3F4F6"))
                )

        table.setStyle(TableStyle(table_style_commands))
        story.append(table)
    else:
        # No data rows — print a friendly message instead of an empty table
        story.append(Paragraph("No transaction records to display.", summary_style))

    # ------------------------------------------------------------------
    # Build (render) the PDF to the file
    # ------------------------------------------------------------------
    doc.build(story)
    return os.path.abspath(output_path)


# ---------------------------------------------------------------------------
# PRIVATE HELPER — _make_title
# ---------------------------------------------------------------------------
def _make_title(user_query: str) -> str:
    """
    Helper: _make_title
    -------------------
    Converts a raw user question into a clean, title-cased report heading.
    Example: "show me all success transactions" → "WisiPay Report: All Success Transactions"
    """
    # Strip leading/trailing whitespace and punctuation
    cleaned = user_query.strip().rstrip("?.")
    # Title-case each word
    titled = " ".join(word.capitalize() for word in cleaned.split())
    return f"WisiPay Report: {titled}"
