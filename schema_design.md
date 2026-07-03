# Schema Design

## 1. Overview
The WisiPay Agentic System is built on a modular three-layer architecture designed to interpret natural language queries, deterministically retrieve relevant log data, and generate accurate, hallucination-free responses.

*   **Layer 1 (Intent Parsing):** Acts as the entry point. It takes a natural language question from the user and uses a localized Large Language Model (LLM) to parse the intent and extract structured filters into a strict JSON format.
*   **Layer 2 (Data Retrieval):** Acts as the deterministic data engine. It reads the JSON query, selectively opens the required log files, applies filtering logic, handles data intersection across multiple logs, and returns a refined, filtered subset of data.
*   **Layer 3 (Response Generation):** Acts as the presentation layer. It receives the original user question and the filtered data from Layer 2, instructing the LLM to generate a clear, human-readable response strictly based on the provided facts.
*   **`main.py`:** Orchestrates the workflow. It manages the command-line interface, user input loop, verbose auditing flags, and passes data between the three layers.

A query flows sequentially: **User Input → Layer 1 (JSON) → Layer 2 (Filtered Data) → Layer 3 (Natural Language Answer) → User Output**.

---

## 2. Query Schema
Layer 1 strictly adheres to a predefined JSON schema. Note: The system implements a specific subset of fields optimized for this project. Fields like `merchant`, `payment_method`, `sort`, or `limit` are intentionally omitted from the schema to align with the available log data structure.

### Core Fields
*   **`intent`** (String, Required): Defines the specific operation to perform. Example: `"count_transactions"`.
*   **`sources`** (Array of Strings, Required): Specifies which log files to scan. Options: `["transactions", "provider_responses", "perf_metrics", "error_codes"]`.
*   **`output_type`** (String, Required): Defines the expected output format. Options: `"count"`, `"list"`, `"summary"`, `"detail"`.

### Filters Object (`filters`)
Contains the criteria used to narrow down the dataset. All fields inside `filters` are Optional (nullable).
*   **`txn_id`** (String | Null): The unique transaction identifier. Example: `"TXN10039"`.
*   **`initiator`** (String | Null): The user who started the transaction. Example: `"Rohan Mehta"`.
*   **`beneficiary`** (String | Null): The receiver of the transaction. Example: `"Amazon"`.
*   **`status`** (Array of Strings | Null): A list of statuses to filter by. Example: `["SUCCESS", "FAILED", "F402"]`.
*   **`date_from`** (String | Null): The start boundary for timestamp filtering. Example: `"2026-05-01"`.
*   **`date_to`** (String | Null): The end boundary for timestamp filtering. Example: `"2026-05-04"`.
*   **`amount_min`** (Number | Null): Minimum transaction amount. Example: `500.00`.
*   **`amount_max`** (Number | Null): Maximum transaction amount. Example: `1000.00`.

---

## 3. Intent Design
The schema supports the following specific intents, defined in `layer1.py`:

1.  **`lookup_transaction`**: Solves targeted investigations for a specific ID. Layer 2 searches all provided sources and extracts the full lifecycle of a single transaction.
2.  **`count_transactions`**: Solves aggregation queries. Layer 2 applies filters (like date ranges) and returns only the final count, skipping detailed row returns to save memory.
3.  **`explain_error`**: Solves diagnostic queries for failed transactions. Layer 2 cross-references transactions with `error_codes.json` to provide human-readable failure reasons.
4.  **`timeout_then_success`**: A complex intent solving the specific problem of identifying retried transactions. Layer 2 uses custom set-intersection logic to find IDs that possess both a `TIMEOUT`/`408` status and a subsequent `SUCCESS`/`200` status.
5.  **`count_failures`**: Similar to count, but implicitly guides the LLM to set `status` filters to failure states.
6.  **`list_transactions`**: Retrieves a list of transactions matching specific criteria. Layer 2 applies deduplication to ensure only the latest state of each transaction is returned.
7.  **`summary_report`**: Gathers high-level data across multiple transactions for broader reporting.

---

## 4. Data Sources
The system queries four distinct data sources based on the `sources` array:

1.  **`transactions.log`**: Contains core lifecycle events (timestamps, IDs, initiators, beneficiaries, amounts, statuses). Queried whenever base transaction details or filtering is required.
2.  **`provider_responses.log`**: Contains external gateway callbacks (provider names, HTTP response codes, provider messages). Queried for diagnostic intents or to see external latency/failures.
3.  **`perf_metrics.log`**: Contains internal system metrics (latency, retry counts). Queried to diagnose systemic slowdowns or retry behavior.
4.  **`error_codes.json`**: A dictionary mapping internal error codes (e.g., "F402") to human-readable explanations. Queried whenever `error_codes` is in the source list to enrich error analysis.

---

## 5. Retrieval Strategy
Layer 2 employs a highly optimized, deterministic retrieval strategy to ensure fast execution and avoid unnecessary processing:

*   **Selective Retrieval**: Files are only opened and parsed if explicitly listed in the `sources` array or implicitly required by the intent (e.g., `timeout_then_success`).
*   **Filtering**: Filters are applied during the initial scan of `transactions.log`.
*   **Intersection Logic**: Once a set of valid `TXN_ID`s is identified from the transactions log, this `valid_txn_ids` set is used to strictly filter `provider_responses.log` and `perf_metrics.log`, ensuring no unrelated rows are processed.
*   **Deduplication**: When `output_type` is set to `"list"`, Layer 2 iterates through the matched records and uses a dictionary keyed by `TXN_ID` to overwrite older entries, ensuring only the latest state of a transaction is returned.
*   **Case-Insensitive Matching**: Fields like `initiator`, `beneficiary`, and `txn_id` are normalized using `.lower()` and `.upper()` to prevent case-mismatch bugs (e.g., matching "txn10015" to "TXN10015").
*   **Timestamp Normalization**: A custom `parse_timestamp` function safely converts both ISO-8601 strings (with 'T' and 'Z') and standard "YYYY-MM-DD HH:MM:SS" strings into comparable `datetime` objects.
*   **Missing-Field Handling**: The system extensively uses Python's `.get()` method with safe defaults to prevent crashes on malformed log lines.

---

## 6. Validation Rules
*   **Layer 1 Validation**: After the LLM generates the JSON, Layer 1 verifies the presence of required root keys (`intent`, `filters`, `sources`). If the schema is broken, it raises a `ValueError`.
*   **Layer 2 Safeties**: Layer 2 assumes filters might be missing or malformed. If a string is passed to `status` instead of an array, Layer 2 automatically wraps it in a list to preserve backwards compatibility.

---

## 7. Error Handling
*   **Broad/Unscoped Queries**: To prevent full memory dumps, Layer 2 implements a strict safety guard. If a query contains no meaningful filters (and isn't a specialized intent like `timeout_then_success`), it intercepts the request and returns `success: False` with the message: *"Your query is too broad. Please add a transaction ID, status, date range, provider, user, or another filter."*
*   **No Matches**: If filters are applied but no data matches, Layer 2 sets `matched_txn_count: 0`. Layer 3 intercepts this and returns a definitive *"I could not find matching data for this question"* without invoking the LLM.
*   **Malformed JSON**: If the LLM output is entirely unparseable, Layer 1 employs a regex fallback to extract JSON blocks from markdown before ultimately throwing an exception caught by `main.py` for graceful failure.

---

## 8. Design Decisions
*   **Separation of Responsibilities**: Using the LLM strictly for natural language translation (Layer 1 & 3) while keeping data retrieval in deterministic Python (Layer 2) entirely eliminates the risk of the AI hallucinating transaction records or doing bad math.
*   **Modular Architecture**: The distinct layers allow developers to test intent parsing independently of data retrieval, greatly enhancing maintainability.
*   **Extensibility**: Adding a new intent or filter requires only a small prompt update in Layer 1 and an additional `if` block in Layer 2. The pipeline itself remains unchanged.

---

## 9. Example Query Flow

**User Question:**
> *"What is the final status of TXN10006, and what concern does it raise?"*

**1. Layer 1 JSON Generation:**
```json
{
  "intent": "lookup_transaction",
  "filters": {
    "txn_id": "TXN10006",
    "initiator": null,
    "beneficiary": null,
    "status": null,
    "date_from": null,
    "date_to": null,
    "amount_min": null,
    "amount_max": null
  },
  "sources": ["transactions", "provider_responses", "error_codes"],
  "output_type": "detail"
}
```

**2. Layer 2 Retrieval:**
*   Scans `transactions.log`, finds records matching `TXN_ID == "TXN10006"`.
*   Adds `"TXN10006"` to `valid_txn_ids`.
*   Scans `provider_responses.log`, extracting only rows matching `"TXN10006"`.
*   Scans `error_codes.json` to extract the definition for status `P102` (identified in the transaction row).
*   Returns a tightly structured dictionary containing only these specific rows and an audit trail.

**3. Layer 3 Response Generation:**
The LLM receives the subset data and generates:
> *"The final status of transaction TXN10006 is P102. This raises a concern because the payment is currently pending, meaning the provider has received the request and is awaiting confirmation from the recipient's bank."*

---

## 10. Conclusion
This schema design achieves a critical balance between flexibility and safety. By enforcing a strict JSON contract in Layer 1, it allows an LLM to reliably map complex human intent to structured data. By executing that schema deterministically in Layer 2, it guarantees zero hallucination, strict memory control via scoped retrieval, and robust error handling. The architecture is highly scalable and uniquely appropriate for parsing secure, high-volume financial logs.
