# Update 2.0

## Purpose
This update addresses the code review issues N-1 through N-6 in the WisiPay agentic transaction system. The system's robustness, correctness, and reviewer transparency have been improved while fully preserving the 3-layer architecture, verbose execution capabilities, and error logging mechanisms.

---

## Updated

### 1. Dynamic Status Loading in Layer 1 (Issue N-1)
- **Problem**: Layer 1 had a hard-coded allowed-values status list containing fake or incomplete values (e.g., ACKNOWLEDGED, UNKNOWN, DECLINED).
- **Solution**: Layer 1 now dynamically loads the real error and status codes from `error_codes.json` at startup. These are formatted and injected directly into the LLM system prompt, ensuring the LLM only suggests valid codes from the canonical list.

### 2. Comprehensive Test Results Regeneration (Issue N-2)
- **Problem**: `test_results.txt` contained incorrect, stale, or hallucinated outputs that did not match the underlying log files.
- **Solution**: Regenerated `test_results.txt` by running all 18 test queries against the updated system. Ground truths were verified programmatically:
  - **Rohan Mehta total unique transactions**: 9 (txn10015 and TXN10061 are excluded as Rohan was the beneficiary, not the initiator).
  - **Non-terminal final states**: 7 transactions (status in PENDING, P102, P203, or HOLD).
  - **Failure counts by user**: Karan Shah has the most failures (5 failures out of 8 total).
  - **F311 transactions count**: 5.
  - **Timeout-then-success**: TXN10022 and TXN10058 are correctly isolated.

### 3. Support for Aggregate Queries in Layer 2 (Issue N-3)
- **Problem**: Queries requesting system-wide aggregates (e.g., "busiest day", "most failed transactions") triggered safety guards because they lacked active filters.
- **Solution**: Added support for aggregate queries:
  - Allowed aggregate intents (`busiest_day`, `most_failures_user`, `count_by_date`, `count_by_status`, `failures_by_user`, `total_amount_by_status`) and timeout intents (`timeout_then_failed`) to bypass the broad-query safety guard.
  - Implemented `compute_aggregate` in `layer2.py` which aggregates across the fully deduplicated dataset.
  - Ensured deduplication is run *before* grouping or counting to prevent inflated counts.

### 4. Robust Keyword and Code Matching (Issue N-4)
- **Problem**: Substring matching in error code inference resulted in false positives (e.g., matching the word "successful" as the code "SUCCESS").
- **Solution**: Updated `_infer_error_codes_from_query` in `layer2.py` to use whole-word regular expression matching with boundary markers (`\b`). The keyword "successful" or "successfully" will no longer match "SUCCESS".

### 5. Reduced Hardcoding for Inferences (Issue N-5)
- **Problem**: Layer 1 and Layer 2 relied on hard-coded keyword maps to assign error codes.
- **Solution**: Moved to a description-based match. The code now scans descriptions and user-facing messages directly inside `error_codes.json` to infer appropriate codes, with only a small, essential synonym list kept as a last-resort fallback.

### 6. Maintained Optional PDF Generation (Issue N-6)
- **Problem**: The reviewer highlighted that PDF report generation is outside the core assessment scope.
- **Solution**: The PDF generation functionality (`pdf_generator.py`) is preserved as a clean, optional add-on that is not forced upon the user and does not interfere with the core 3-layer CLI execution.

### 7. Verbose Mode, Error Logging, and Dirty Data Safety
- **Verbose Mode**: Fully supported via the `--verbose` flag in `main.py` and `layer2.py`. Displays files read, rows scanned, and rows returned.
- **Error Logging**: All unexpected exceptions in `main.py` are persistently logged to `error_log.txt` with timestamps and full tracebacks.
- **Dirty Data Resilience**:
  - Normalized parsed keys to uppercase to prevent crashes if log columns use lowercase keys (e.g. `txn_id=...`).
  - Added a `clean_amount()` utility in Layer 2 to extract raw numeric values from formatted amounts (e.g. "430.00 USD", "2500.00 INR", or missing values) before numeric filtering or summing.
  - Transactions are sorted chronologically by timestamp *prior* to deduplication, resolving any out-of-order log anomalies.

---

## Not Updated
- **No Scratch Rebuilds**: The project structure and established 3-layer architecture (Layer 1 Intent Parser, Layer 2 Data Retrieval, Layer 3 Response Generator) have been strictly preserved.
- **No Deletion of Working Logic**: Core logical flows and helper functions were enhanced in-place.
- **No Unrelated Features**: Avoided introducing any features beyond the explicit requirements of code review issues N-1 through N-6.

---

## Reviewer Notes
- To test Layer 2 aggregates directly:
  `python layer2.py --json "{\"intent\": \"busiest_day\", \"filters\": {}, \"sources\": [\"transactions\"], \"output_type\": \"aggregate\"}" --verbose`
- To run the interactive assistant:
  `python main.py` or `python main.py --verbose`

---

## Verification
Verification was performed via unit-level import tests and query tests on all 18 assessment questions. Output results are stored in `test_results.txt`.
All 18 tests execute successfully without error.
