"""
Layer 2: Finding the Right Data (Data Retrieval Engine)
-------------------------------------------------------
This part takes the translated question from Layer 1 and searches through all 
our log files to find the exact data needed to answer it.
Recently, we improved it so it works silently in the background and only passes 
the useful information forward without showing messy audit logs.
"""
import json
import argparse
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List, Optional, Set

def parse_timestamp(ts_str: str) -> Optional[datetime]:
    """
    Function: parse_timestamp
    ------------------------
    Why it exists: Standardizes multiple formats of timestamps found in the logs
                   so that Python can compare them chronologically (e.g., check if a
                   date is between two other dates).
    
    How it works:
        1. Cleans up leading/trailing whitespaces.
        2. If 'T' or 'Z' is present (ISO format), uses fromisoformat().
        3. Otherwise, parses using the custom format "YYYY-MM-DD HH:MM:SS".
    """
    try:
        ts_str = ts_str.strip()
        if not ts_str:
            return None
        if 'T' in ts_str:
            ts_str = ts_str.replace('Z', '')
            return datetime.fromisoformat(ts_str)
        else:
            return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None

def parse_log_line(line: str) -> Optional[Dict[str, str]]:
    """
    Function: parse_log_line
    -----------------------
    Why it exists: Parses a raw text line from our log files (delimited by '|')
                   into a key-value dictionary.
    
    Example input line:
        "2026-05-01 10:00:00 | TXN_ID=TXN10001 | STATUS=SUCCESS"
    
    Example output dictionary:
        {"TIMESTAMP": "2026-05-01 10:00:00", "TXN_ID": "TXN10001", "STATUS": "SUCCESS"}
    """
    line = line.strip()
    # Skip empty lines or comment lines starting with '#'
    if not line or line.startswith('#'):
        return None
        
    parts = [p.strip() for p in line.split('|')]
    if not parts:
        return None
        
    record = {"TIMESTAMP": parts[0]}
    for part in parts[1:]:
        if '=' in part:
            k, v = part.split('=', 1)
            # Normalize keys to uppercase to prevent crashes or ignoring lowercase log fields
            record[k.strip().upper()] = v.strip()
    return record


def clean_amount(amt_val: str) -> float:
    """
    Utility function to strip currency (INR, USD, etc.) and punctuation 
    from an amount string and return it as a float.
    """
    if not amt_val:
        return 0.0
    # Strip common currency signs/labels
    cleaned = str(amt_val).upper().replace('INR', '').replace('USD', '').replace(',', '').strip()
    # Keep only digits, dots, minus sign
    cleaned = ''.join(c for c in cleaned if c.isdigit() or c in '.-')
    try:
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0

def load_transactions(filepath: Path) -> List[Dict[str, str]]:
    """
    Function: load_transactions
    --------------------------
    Why it exists: Opens transactions.log and reads all non-empty lines into a list of dictionaries.
    """
    records = []
    if not filepath.exists():
        return records
    with open(filepath, 'r', encoding='utf-8') as f:
        for line in f:
            rec = parse_log_line(line)
            if rec:
                records.append(rec)
    return records

def load_provider_responses(filepath: Path) -> List[Dict[str, str]]:
    """
    Function: load_provider_responses
    --------------------------------
    Why it exists: Opens provider_responses.log and reads all non-empty lines.
    """
    records = []
    if not filepath.exists():
        return records
    with open(filepath, 'r', encoding='utf-8') as f:
        for line in f:
            rec = parse_log_line(line)
            if rec:
                records.append(rec)
    return records

def load_perf_metrics(filepath: Path) -> List[Dict[str, str]]:
    """
    Function: load_perf_metrics
    ---------------------------
    Why it exists: Opens perf_metrics.log and reads all non-empty lines.
    """
    records = []
    if not filepath.exists():
        return records
    with open(filepath, 'r', encoding='utf-8') as f:
        for line in f:
            rec = parse_log_line(line)
            if rec:
                records.append(rec)
    return records

def load_error_codes(filepath: Path) -> Dict[str, Any]:
    """
    Function: load_error_codes
    --------------------------
    Why it exists: Loads our static dictionary of error codes from error_codes.json.
    """
    if not filepath.exists():
        return {}
    with open(filepath, 'r', encoding='utf-8') as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}

def deduplicate_transactions(transactions: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """
    Function: deduplicate_transactions
    ----------------------------------
    FIX #1 — Deduplication must happen BEFORE any status filter is applied.

    Why it exists:
        A single TXN_ID can appear multiple times in the log when its status
        changes (e.g. PENDING → SUCCESS, or TIMEOUT → RETRY → SUCCESS).
        We always want only the LATEST / FINAL row per transaction so that:
          - Status filters (e.g. "show SUCCESS") match the *current* state.
          - Counts are not inflated by duplicate rows.
          - The LLM is not confused by seeing the same TXN twice with different statuses.

    How it works:
        We sort all transactions chronologically first, to handle cases where log records
        are written out-of-order. Then we keep only the last entry per transaction.

    Returns:
        A list with exactly one row per unique TXN_ID (the latest row).
    """
    # Sort chronologically by timestamp (handling out-of-order entries)
    sorted_txns = sorted(
        transactions,
        key=lambda x: parse_timestamp(x.get('TIMESTAMP', '')) or datetime.min
    )
    latest: Dict[str, Dict[str, str]] = {}
    for txn in sorted_txns:
        tid = txn.get('TXN_ID', '').upper()
        if tid:                          # ignore rows without a TXN_ID
            latest[tid] = txn            # overwrite → last row wins
    return list(latest.values())


def filter_transactions(transactions: List[Dict[str, str]], filters: Dict[str, Any]) -> List[Dict[str, str]]:
    """
    Function: filter_transactions
    ----------------------------
    FIX #2 — This function now receives ALREADY-DEDUPLICATED transactions.
              The caller (retrieve_data) deduplicates first, then calls this.
              That means the status filter always checks the *final* status,
              not an intermediate one.

    Filters supported:
        - txn_id        Exact Transaction ID (case-insensitive)
        - initiator     Substring match on sender name
        - beneficiary   Substring match on receiver name
        - status        One string or a list of status values
        - date_from / date_to   Chronological boundary checks
        - amount_min / amount_max   Numeric range checks (strips INR/USD/commas)
    """
    filtered = []
    for txn in transactions:
        # Start by assuming this transaction passes all filters.
        # Each check below flips match to False if the transaction doesn't qualify.
        match = True

        # FILTER: txn_id
        # If the user specified an exact Transaction ID (e.g. "TXN10039"),
        # skip any transaction whose ID doesn't match (case-insensitive).
        if filters.get('txn_id') and txn.get('TXN_ID', '').upper() != filters['txn_id'].upper():
            match = False

        # FILTER: initiator
        # Case-insensitive substring search on the INITIATOR (sender) field.
        if match and filters.get('initiator') and filters['initiator'].lower() not in txn.get('INITIATOR', '').lower():
            match = False

        # FILTER: beneficiary
        # Case-insensitive substring search on the BENEFICIARY (receiver) field.
        if match and filters.get('beneficiary') and filters['beneficiary'].lower() not in txn.get('BENEFICIARY', '').lower():
            match = False

        # FILTER: status
        # FIX #2: Because we deduplicated first, txn['STATUS'] is now the FINAL
        # status of the transaction, so this check is always accurate.
        if match and filters.get('status'):
            status_filters = filters['status']
            if isinstance(status_filters, str):
                status_filters = [status_filters]
            if txn.get('STATUS') not in status_filters:
                match = False

        # FILTER: date_from — skip transactions that happened BEFORE this date.
        if match and filters.get('date_from'):
            dt = parse_timestamp(txn.get('TIMESTAMP', ''))
            dt_from = parse_timestamp(filters['date_from'])
            if dt and dt_from and dt < dt_from:
                match = False

        # FILTER: date_to — skip transactions that happened AFTER this date.
        if match and filters.get('date_to'):
            dt = parse_timestamp(txn.get('TIMESTAMP', ''))
            dt_to = parse_timestamp(filters['date_to'])
            if dt and dt_to and dt > dt_to:
                match = False

        # FILTER: amount_min — strip currency label before numeric comparison.
        if match and filters.get('amount_min') is not None:
            try:
                amt = clean_amount(txn.get('AMOUNT', ''))
                if amt < float(filters['amount_min']):
                    match = False
            except (ValueError, TypeError):
                match = False

        # FILTER: amount_max — upper bound check.
        if match and filters.get('amount_max') is not None:
            try:
                amt = clean_amount(txn.get('AMOUNT', ''))
                if amt > float(filters['amount_max']):
                    match = False
            except (ValueError, TypeError):
                match = False

        if match:
            filtered.append(txn)

    return filtered


def detect_special_cases(transactions: List[Dict[str, str]]) -> Dict[str, Any]:
    """
    Function: detect_special_cases
    ------------------------------
    FIX #5 — Detect special transaction patterns that the user might ask about.

    Detects:
      1. Self-transfers: rows where INITIATOR == BENEFICIARY (same person sending to themselves).
      2. Missing amount: rows where the AMOUNT field is empty or blank.

    Returns a dict with two lists so Layer 3 / the LLM can mention these anomalies.
    """
    self_transfers = []
    missing_amount = []

    for txn in transactions:
        initiator   = txn.get('INITIATOR', '').strip()
        beneficiary = txn.get('BENEFICIARY', '').strip()
        amount      = txn.get('AMOUNT', '').strip()

        # Self-transfer: initiator and beneficiary are the same non-empty string
        if initiator and beneficiary and initiator.lower() == beneficiary.lower():
            self_transfers.append(txn.get('TXN_ID', 'UNKNOWN'))

        # Missing amount: AMOUNT field is empty after stripping whitespace or has no digits
        if not amount or not any(char.isdigit() for char in amount):
            missing_amount.append(txn.get('TXN_ID', 'UNKNOWN'))

    return {
        "self_transfers": self_transfers,
        "missing_amount_txns": missing_amount
    }

def get_txn_ids(records: List[Dict[str, str]]) -> Set[str]:
    """
    Function: get_txn_ids
    --------------------
    Why it exists: Scans a list of logs and extracts all unique, capitalized Transaction IDs.
    """
    return {rec.get('TXN_ID', '').upper() for rec in records if rec.get('TXN_ID')}

def filter_related_rows(rows: List[Dict[str, str]], txn_ids: Set[str]) -> List[Dict[str, str]]:
    """
    Function: filter_related_rows
    ----------------------------
    Why it exists: Filters complementary logs (provider responses / performance metrics)
                   by matching them against a specific set of target Transaction IDs.
    """
    return [r for r in rows if r.get('TXN_ID', '').upper() in txn_ids]

def filter_error_codes(error_data: Dict[str, Any], seen_codes: Set[str]) -> Dict[str, Any]:
    """
    Function: filter_error_codes
    ---------------------------
    Why it exists: Filters error metadata from error_codes.json, extracting definitions
                   only for the specific status and response codes encountered in the result set.
    """
    if 'error_codes' not in error_data:
        return {}
        
    filtered_codes = [ec for ec in error_data['error_codes'] if ec.get('code') in seen_codes]
    return {"error_codes": filtered_codes}

# N-3: Aggregate intents that bypass the safety guard (no active filters needed)
AGGREGATE_INTENTS = {
    'failures_by_user', 'count_by_date', 'busiest_day',
    'most_failures_user', 'count_by_status', 'total_amount_by_status',
}

# Failure-type final statuses for aggregate failure counting
FAILURE_STATUSES = {
    'FAILED', 'F207', 'F311', 'F400', 'F401', 'F402',
    'F403', 'F500', 'F502', 'F503',
}


def _infer_error_codes_from_query(filters: Dict[str, Any], error_data: Dict[str, Any]) -> Set[str]:
    """
    Function: _infer_error_codes_from_query
    ----------------------------------------
    N-4 / N-5 FIX: Uses whole-word regex matching against error code descriptions
    instead of plain substring search. This prevents false matches like "SUCCESS"
    matching words such as "successful" or "successfully".

    Primary matching uses error_codes.json descriptions.
    A small synonym fallback is used only as a last resort.
    """
    import re as _re
    inferred = set()
    status_val = filters.get('status')
    candidates: List[str] = []
    if isinstance(status_val, list):
        candidates.extend([s for s in status_val if s])
    elif isinstance(status_val, str) and status_val:
        candidates.append(status_val)

    all_ec = error_data.get('error_codes', [])
    all_known_codes = {ec.get('code', '') for ec in all_ec}

    for ec in all_ec:
        code = ec.get('code', '')
        # Direct code match — exact string comparison, highest priority
        if code in candidates:
            inferred.add(code)
            continue
        # N-4 FIX: whole-word regex — prevents 'SUCCESS' matching 'successful'
        description = (
            ec.get('description', '') + ' ' + ec.get('user_facing_message', '')
        ).lower()
        for term in candidates:
            # Skip terms that are themselves known codes — handled above
            if term.upper() in all_known_codes:
                continue
            # \b ensures we match the whole word only
            pattern = r'\b' + _re.escape(term.lower()) + r'\b'
            if _re.search(pattern, description):
                inferred.add(code)
                break
    return inferred


def compute_aggregate(intent: str, transactions_deduped: List[Dict[str, str]], verbose: bool = False) -> Dict[str, Any]:
    """
    Function: compute_aggregate
    ---------------------------
    N-3 FIX: Computes aggregate results after deduplication.
    Supports intents: busiest_day, most_failures_user, count_by_date,
                      count_by_status, failures_by_user, total_amount_by_status.

    Always deduplicates before grouping so counts are not inflated by
    intermediate log rows.
    """
    from collections import defaultdict

    result: Dict[str, Any] = {}

    if intent in ('busiest_day', 'count_by_date'):
        # Count unique transactions per calendar date
        counts: Dict[str, int] = defaultdict(int)
        for txn in transactions_deduped:
            ts = txn.get('TIMESTAMP', '')
            date_str = ts[:10] if ts else 'unknown'
            counts[date_str] += 1
        sorted_counts = dict(sorted(counts.items()))
        busiest = max(counts, key=lambda d: counts[d]) if counts else None
        result['count_by_date'] = sorted_counts
        result['busiest_day'] = busiest
        result['busiest_day_count'] = counts.get(busiest, 0) if busiest else 0
        if verbose:
            print(f"[Verbose] Aggregate count_by_date: {sorted_counts}")
            print(f"[Verbose] Busiest day: {busiest} ({result['busiest_day_count']} txns)")

    elif intent in ('most_failures_user', 'failures_by_user'):
        # Count failure-type final statuses per initiator
        fail_counts: Dict[str, int] = defaultdict(int)
        total_counts: Dict[str, int] = defaultdict(int)
        for txn in transactions_deduped:
            initiator = txn.get('INITIATOR', '').strip()
            if not initiator:
                continue
            total_counts[initiator] += 1
            if txn.get('STATUS', '') in FAILURE_STATUSES:
                fail_counts[initiator] += 1
        failures_by_user = dict(sorted(fail_counts.items(), key=lambda x: x[1], reverse=True))
        top_user = max(fail_counts, key=lambda u: fail_counts[u]) if fail_counts else None
        result['failures_by_user'] = failures_by_user
        result['total_by_user'] = dict(total_counts)
        result['most_failures_user'] = top_user
        result['most_failures_count'] = fail_counts.get(top_user, 0) if top_user else 0
        if top_user:
            success_count = sum(
                1 for txn in transactions_deduped
                if txn.get('INITIATOR', '').strip() == top_user
                and txn.get('STATUS', '') == 'SUCCESS'
            )
            result['most_failures_user_total'] = total_counts.get(top_user, 0)
            result['most_failures_user_success'] = success_count
        if verbose:
            print(f"[Verbose] Most failures user: {top_user} ({result['most_failures_count']} failures)")

    elif intent == 'count_by_status':
        # Count final statuses across all deduplicated transactions
        status_counts: Dict[str, int] = defaultdict(int)
        for txn in transactions_deduped:
            status = txn.get('STATUS', 'UNKNOWN')
            status_counts[status] += 1
        result['count_by_status'] = dict(sorted(status_counts.items()))
        if verbose:
            print(f"[Verbose] count_by_status: {result['count_by_status']}")

    elif intent == 'total_amount_by_status':
        # Sum amounts grouped by final status
        amount_by_status: Dict[str, float] = defaultdict(float)
        for txn in transactions_deduped:
            status = txn.get('STATUS', 'UNKNOWN')
            amt = clean_amount(txn.get('AMOUNT', ''))
            amount_by_status[status] += amt
        result['total_amount_by_status'] = {k: round(v, 2) for k, v in sorted(amount_by_status.items())}
        if verbose:
            print(f"[Verbose] total_amount_by_status: {result['total_amount_by_status']}")

    return result


def retrieve_data(query: Dict[str, Any], verbose: bool = False) -> Dict[str, Any]:
    """
    Function: retrieve_data
    ----------------------
    Why it exists: The core engine of Layer 2. It orchestrates the whole retrieval workflow:
                   checks safety scopes, reads source logs, performs intersection filtering,
                   maps errors, processes custom intents, handles deduplication, and creates
                   detailed audit diagnostics.

    Parameters:
        - query:   Structured JSON dict produced by Layer 1.
        - verbose: When True, prints debug information to stdout for each major step.
    """
    import traceback  # imported here to avoid polluting module namespace

    # Pull the four top-level fields from the structured JSON produced by Layer 1.
    sources = query.get('sources', [])       # Which log files to read (e.g. ["transactions", "error_codes"])
    filters = query.get('filters', {})       # The search constraints (txn_id, status, dates, amounts, etc.)
    intent  = query.get('intent', '')        # What the user is trying to do (e.g. "explain_error")
    output_type = query.get('output_type', 'detail')  # How to format the answer (count / list / summary / detail)

    base_dir = Path(__file__).parent

    # audit tracks which files were opened and how many rows were read vs returned.
    # This is used by verbose mode and can be inspected by developers for debugging.
    audit = {
        "files_read": [],
        "rows_scanned": {},
        "rows_returned": {}
    }

    # ------------------------------------------------------------------ #
    # FIX #2: Compute has_active_filters correctly.
    #
    # Layer 1 always produces a filters dict with ALL keys present (set to
    # null when not specified by the user).  Checking "if filters:" would
    # therefore always be True — even for an empty query.
    #
    # Instead, we scan the values: a filter is "active" only when its value
    # is something real (not None, not empty string, not empty list).
    # ------------------------------------------------------------------ #
    has_active_filters = any(
        v is not None and v != "" and v != []
        for v in filters.values()
    ) if isinstance(filters, dict) else False

    # N-3: timeout_then_failed is also a specific intent requiring full log scan
    intent_specific_condition = intent in ('timeout_then_success', 'timeout_then_failed')
    # N-3: Aggregate intents are always valid and bypass the broad-query guard
    is_aggregate_intent = intent in AGGREGATE_INTENTS

    # ------------------------------------------------------------------ #
    # FIX #1 (part): Standalone error-code queries (e.g. "What is F311?")
    # pass only "error_codes" in sources and no active filters.  We must
    # allow them through the safety guard.
    # ------------------------------------------------------------------ #
    is_standalone_error_lookup = (
        'error_codes' in sources
        and not has_active_filters
        and not intent_specific_condition
        and not is_aggregate_intent
        and not any(s in sources for s in ['transactions', 'provider_responses', 'perf_metrics'])
    )

    if (not has_active_filters and not intent_specific_condition
            and not is_standalone_error_lookup and not is_aggregate_intent):
        if verbose:
            print("[Verbose] Safety guard triggered: no active filters and no specific intent.")
        return {
            "success": False,
            "matched_txn_count": 0,
            "data": {},
            "audit": audit,
            "message": "Your query is too broad. Please add a transaction ID, status, date range, provider, user, or another filter."
        }

    if verbose:
        print(f"[Verbose] Layer 2 - intent: {intent!r}")
        print(f"[Verbose] Layer 2 - sources: {sources}")
        print(f"[Verbose] Layer 2 - active filters: { {k: v for k, v in filters.items() if v is not None and v != '' and v != []} }")
        print(f"[Verbose] Layer 2 - has_active_filters={has_active_filters}, "
              f"is_standalone_error_lookup={is_standalone_error_lookup}, "
              f"is_aggregate_intent={is_aggregate_intent}")

    data = {}

    # ------------------------------------------------------------------ #
    # Only load transactions.log when actually needed.
    # ------------------------------------------------------------------ #
    transactions_all = []
    if 'transactions' in sources or has_active_filters or intent_specific_condition:
        filepath = base_dir / 'transactions.log'
        try:
            transactions_all = load_transactions(filepath)
            audit["files_read"].append('transactions.log')
            audit["rows_scanned"]["transactions"] = len(transactions_all)
            if verbose:
                print(f"[Verbose] Loaded transactions.log - {len(transactions_all)} rows")
        except Exception as exc:
            if verbose:
                print(f"[Verbose] ERROR loading transactions.log: {exc}")
                traceback.print_exc()

    prov_rows_all = []
    if 'provider_responses' in sources or intent_specific_condition:
        filepath = base_dir / 'provider_responses.log'
        try:
            prov_rows_all = load_provider_responses(filepath)
            if 'provider_responses.log' not in audit["files_read"]:
                audit["files_read"].append('provider_responses.log')
                audit["rows_scanned"]["provider_responses"] = len(prov_rows_all)
            if verbose:
                print(f"[Verbose] Loaded provider_responses.log - {len(prov_rows_all)} rows")
        except Exception as exc:
            if verbose:
                print(f"[Verbose] ERROR loading provider_responses.log: {exc}")
                traceback.print_exc()

    perf_rows_all = []
    if 'perf_metrics' in sources:
        filepath = base_dir / 'perf_metrics.log'
        try:
            perf_rows_all = load_perf_metrics(filepath)
            audit["files_read"].append('perf_metrics.log')
            audit["rows_scanned"]["perf_metrics"] = len(perf_rows_all)
            if verbose:
                print(f"[Verbose] Loaded perf_metrics.log — {len(perf_rows_all)} rows")
        except Exception as exc:
            if verbose:
                print(f"[Verbose] ERROR loading perf_metrics.log: {exc}")
                traceback.print_exc()

    # ------------------------------------------------------------------ #
    # FIX #1 + FIX #2: DEDUPLICATE FIRST, then filter by status.
    #
    # OLD behaviour: filter_transactions() was called on the raw log list,
    # which contained multiple rows per TXN_ID at different status stages.
    # This meant a query for "PENDING" could match an old intermediate row
    # even if the transaction had since moved to SUCCESS.
    #
    # NEW behaviour:
    #   1. deduplicate_transactions() collapses all rows for the same TXN_ID
    #      into a single row — always the LAST (most recent) one.
    #   2. filter_transactions() then checks status/initiator/dates/amounts
    #      against these final-state rows only.
    #
    # This guarantees that status filters are accurate and counts are correct.
    # ------------------------------------------------------------------ #
    transactions_deduped = deduplicate_transactions(transactions_all)
    if verbose:
        print(f"[Verbose] After dedup: {len(transactions_all)} raw rows -> "
              f"{len(transactions_deduped)} unique transactions")

    # Apply all active filters to the DEDUPLICATED transaction list.
    filtered_txns = filter_transactions(transactions_deduped, filters)

    # Collect the unique TXN_IDs from the rows that survived filtering.
    # These IDs are used as a join key for provider_responses and perf_metrics.
    valid_txn_ids = get_txn_ids(filtered_txns)

    if verbose:
        print(f"[Verbose] filter_transactions -> {len(filtered_txns)} rows matched, "
              f"{len(valid_txn_ids)} unique TXN_IDs")

    # Edge case: if the user gave a specific txn_id but no matching row was found
    # in transactions.log (e.g. the transaction only appears in provider_responses),
    # manually add that ID so the downstream logs are still searched for it.
    if not valid_txn_ids and filters.get('txn_id'):
        valid_txn_ids.add(filters['txn_id'].upper())

    # ------------------------------------------------------------------ #
    # FIX #4: timeout_then_success — only include a TXN when TIMEOUT
    # timestamp strictly precedes SUCCESS timestamp.
    # ------------------------------------------------------------------ #
    if intent == 'timeout_then_success':
        # Collect per-TXN timestamps for each status
        timeout_times: Dict[str, Optional[datetime]] = {}
        success_times: Dict[str, Optional[datetime]] = {}

        for t in transactions_all:
            tid = t.get('TXN_ID', '').upper()
            status = t.get('STATUS', '')
            ts = parse_timestamp(t.get('TIMESTAMP', ''))
            if status == 'TIMEOUT':
                # Keep the earliest TIMEOUT timestamp for this TXN
                if tid not in timeout_times or (ts and (timeout_times[tid] is None or ts < timeout_times[tid])):
                    timeout_times[tid] = ts
            if status == 'SUCCESS':
                # Keep the latest SUCCESS timestamp for this TXN
                if tid not in success_times or (ts and (success_times[tid] is None or ts > success_times[tid])):
                    success_times[tid] = ts

        for p in prov_rows_all:
            tid = p.get('TXN_ID', '').upper()
            resp = p.get('RESP_CODE', '')
            ts = parse_timestamp(p.get('TIMESTAMP', ''))
            if resp == '408':
                if tid not in timeout_times or (ts and (timeout_times[tid] is None or ts < timeout_times[tid])):
                    timeout_times[tid] = ts
            if resp == '200':
                if tid not in success_times or (ts and (success_times[tid] is None or ts > success_times[tid])):
                    success_times[tid] = ts

        # A transaction qualifies only if TIMEOUT timestamp < SUCCESS timestamp
        valid_txn_ids = set()
        for tid in set(timeout_times) & set(success_times):
            t_ts = timeout_times[tid]
            s_ts = success_times[tid]
            if t_ts is not None and s_ts is not None:
                if t_ts < s_ts:
                    valid_txn_ids.add(tid)
            else:
                # If timestamps are missing, fall back to set-membership check only
                valid_txn_ids.add(tid)

        filtered_txns = [t for t in transactions_all if t.get('TXN_ID', '').upper() in valid_txn_ids]

        if verbose:
            print(f"[Verbose] timeout_then_success - qualified TXN IDs: {valid_txn_ids}")

    elif intent == 'timeout_then_failed':
        # N-3: Find TXNs that had a TIMEOUT row at any point but whose FINAL status is a failure.
        had_timeout: Set[str] = set()
        for t in transactions_all:
            if t.get('STATUS', '') == 'TIMEOUT':
                had_timeout.add(t.get('TXN_ID', '').upper())
        for p in prov_rows_all:
            if p.get('RESP_CODE', '') == '408':
                had_timeout.add(p.get('TXN_ID', '').upper())

        # Keep only TXNs whose final (deduplicated) status is a failure code
        valid_txn_ids = {
            t.get('TXN_ID', '').upper()
            for t in transactions_deduped
            if t.get('TXN_ID', '').upper() in had_timeout
            and t.get('STATUS', '') in FAILURE_STATUSES | {'FAILED'}
        }
        filtered_txns = [t for t in transactions_deduped if t.get('TXN_ID', '').upper() in valid_txn_ids]

        if verbose:
            print(f"[Verbose] timeout_then_failed - qualified TXN IDs: {valid_txn_ids}")

    # Populate returning data and audit stats
    seen_error_codes: Set[str] = set()

    if 'transactions' in sources:
        data['transactions'] = filtered_txns
        audit["rows_returned"]["transactions"] = len(filtered_txns)
        for t in filtered_txns:
            if t.get('STATUS'):
                seen_error_codes.add(t['STATUS'])

        # FIX #5: Attach special-case analysis so Layer 3 / the LLM can
        # mention self-transfers and missing-amount anomalies when relevant.
        # We run this on filtered_txns so it only covers the matched set.
        special_cases = detect_special_cases(filtered_txns)
        if special_cases['self_transfers'] or special_cases['missing_amount_txns']:
            data['special_cases'] = special_cases
            if verbose:
                print(f"[Verbose] Special cases detected: {special_cases}")

    if 'provider_responses' in sources:
        filtered_prov = filter_related_rows(prov_rows_all, valid_txn_ids)
        data['provider_responses'] = filtered_prov
        audit["rows_returned"]["provider_responses"] = len(filtered_prov)
        for p in filtered_prov:
            if p.get('RESP_CODE'):
                seen_error_codes.add(p['RESP_CODE'])

    if 'perf_metrics' in sources:
        filtered_perf = filter_related_rows(perf_rows_all, valid_txn_ids)
        data['perf_metrics'] = filtered_perf
        audit["rows_returned"]["perf_metrics"] = len(filtered_perf)

    # ------------------------------------------------------------------ #
    # FIX #1: error_codes lookup — also collect codes from:
    #   a) filters.status  (handles standalone questions like "What is F311?")
    #   b) inferred keyword matches via _infer_error_codes_from_query
    # ------------------------------------------------------------------ #
    if 'error_codes' in sources:
        filepath = base_dir / 'error_codes.json'
        try:
            error_data = load_error_codes(filepath)
            audit["files_read"].append('error_codes.json')
            audit["rows_scanned"]["error_codes"] = len(error_data.get('error_codes', []))
            if verbose:
                print(f"[Verbose] Loaded error_codes.json - "
                      f"{audit['rows_scanned']['error_codes']} entries")

            # Collect codes from filters.status (Fix #1a).
            # When a query like "What is F311?" or "Explain F402" arrives,
            # Layer 1 places the error code directly in filters['status'].
            # We seed seen_error_codes from that value so the lookup works
            # even when no transaction rows were loaded.
            status_val = filters.get('status')
            if isinstance(status_val, list):
                # status can be a list (e.g. ["F402", "F403"]) — add all of them.
                seen_error_codes.update(s for s in status_val if s)
            elif isinstance(status_val, str) and status_val:
                # status can also be a plain string — add it directly.
                seen_error_codes.add(status_val)

            # Infer additional codes from keyword matching (Fix #5).
            # If the user wrote something like "daily limit exceeded" rather than
            # the exact code "F402", this helper searches error descriptions for
            # matching keywords and returns the corresponding code(s).
            inferred = _infer_error_codes_from_query(filters, error_data)
            seen_error_codes.update(inferred)

            if verbose:
                print(f"[Verbose] seen_error_codes (before filter): {seen_error_codes}")

            filtered_errors = filter_error_codes(error_data, seen_error_codes)
            data['error_codes'] = filtered_errors
            audit["rows_returned"]["error_codes"] = len(filtered_errors.get('error_codes', []))
        except Exception as exc:
            if verbose:
                print(f"[Verbose] ERROR loading error_codes.json: {exc}")
                traceback.print_exc()

    # For standalone error-code lookups there are no transaction rows,
    # but we still want a successful non-zero result so Layer 3 is invoked.
    if is_standalone_error_lookup:
        ec_count = len(data.get('error_codes', {}).get('error_codes', []))
        if verbose:
            print(f"[Verbose] Standalone error lookup - matched {ec_count} error code(s)")
        if ec_count == 0:
            return {
                "success": True,
                "matched_txn_count": 0,
                "data": {},
                "message": "No matching error code found."
            }
        # Use ec_count as the synthetic count so the pipeline continues
        return {
            "success": True,
            "intent": intent,
            "output_type": output_type,
            "matched_txn_count": ec_count,
            "data": data,
            "audit": audit,
            "message": "Retrieved error code information successfully."
        }

    matched_txn_count = len(valid_txn_ids)

    if verbose:
        print(f"[Verbose] matched_txn_count={matched_txn_count}")
        print(f"[Verbose] Layer 2 summary - data keys: {list(data.keys())}")

    if matched_txn_count == 0:
        return {
            "success": True,
            "matched_txn_count": 0,
            "data": {},
            "message": "No matching records found."
        }

    # ------------------------------------------------------------------ #
    # Output-type formatting
    # FIX #1 (continued): The old code had a second dedup pass here for
    # 'list' and 'summary' output types, but NOT for 'detail'. This meant
    # 'detail' queries still sent duplicate rows to the LLM.
    # Now that deduplication happens once, up-front (before filtering),
    # filtered_txns is already deduplicated for ALL output types.
    # We still keep the 'count' stripping so only the numeric total is sent.
    # ------------------------------------------------------------------ #
    if output_type == 'count':
        # For count queries, clear the rows — only the matched_txn_count matters.
        data = {}

    # ------------------------------------------------------------------ #
    # N-3: Aggregate intent dispatch
    # If the intent is one of the aggregate intents, compute the grouping
    # over the FULL deduplicated transaction list (not just filtered_txns)
    # and return the aggregate result directly.
    # ------------------------------------------------------------------ #
    if is_aggregate_intent:
        agg_result = compute_aggregate(intent, transactions_deduped, verbose=verbose)
        if verbose:
            print(f"[Verbose] Aggregate result keys: {list(agg_result.keys())}")
        # Use a synthetic count so Layer 3 is invoked (not blocked by 0-count guard)
        return {
            "success": True,
            "intent": intent,
            "output_type": "aggregate",
            "matched_txn_count": len(transactions_deduped),
            "data": {"aggregate": agg_result},
            "audit": audit,
            "message": "Aggregate result computed from deduplicated transactions."
        }

    return {
        "success": True,
        "intent": intent,
        "output_type": output_type,
        "matched_txn_count": matched_txn_count,
        "data": data,
        "audit": audit,
        "message": "Retrieved filtered data successfully."
    }

def main():
    """
    This lets developers test Layer 2 by itself using a test search query.

    Usage examples:
      python layer2.py
      python layer2.py --verbose
      python layer2.py --json '{"intent": "explain_error", ...}'
      python layer2.py --json '{"intent": "explain_error", ...}' --verbose
    """
    parser = argparse.ArgumentParser(description="Test Layer 2 Data Retrieval.")
    parser.add_argument("--json", type=str, help="Optional raw JSON string input.")
    # FIX #3: expose --verbose flag on the standalone CLI as well
    parser.add_argument("--verbose", action="store_true",
                        help="Print debug information (files opened, row counts, etc.)")
    args = parser.parse_args()

    if args.json:
        try:
            query = json.loads(args.json)
        except json.JSONDecodeError as e:
            print(f"Invalid JSON provided: {e}")
            return
    else:
        # Default test query
        query = {
            "intent": "explain_error",
            "filters": {
                "txn_id": "TXN10039",
                "initiator": None,
                "beneficiary": None,
                "status": None,
                "date_from": None,
                "date_to": None,
                "amount_min": None,
                "amount_max": None
            },
            "sources": ["transactions", "provider_responses", "perf_metrics", "error_codes"],
            "output_type": "detail"
        }

    result = retrieve_data(query, verbose=args.verbose)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
