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
            record[k.strip()] = v.strip()
    return record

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

def filter_transactions(transactions: List[Dict[str, str]], filters: Dict[str, Any]) -> List[Dict[str, str]]:
    """
    Function: filter_transactions
    ----------------------------
    Why it exists: Iterates over the entire list of parsed transactions and selects only
                   those that match all constraints specified in the filters query.
    
    Filters supported:
        - txn_id (Case-insensitive matching)
        - initiator (Sub-string search, case-insensitive)
        - beneficiary (Sub-string search, case-insensitive)
        - status (Accepts a string or a list of status values)
        - date_from / date_to (Chronological boundary checks)
        - amount_min / amount_max (Value range checks, stripping currency symbols like INR/USD)
    """
    filtered = []
    for txn in transactions:
        match = True
        
        if filters.get('txn_id') and txn.get('TXN_ID', '').upper() != filters['txn_id'].upper():
            match = False
            
        if match and filters.get('initiator') and filters['initiator'].lower() not in txn.get('INITIATOR', '').lower():
            match = False
            
        if match and filters.get('beneficiary') and filters['beneficiary'].lower() not in txn.get('BENEFICIARY', '').lower():
            match = False
            
        if match and filters.get('status'):
            status_filters = filters['status']
            if isinstance(status_filters, str):
                status_filters = [status_filters]
            if txn.get('STATUS') not in status_filters:
                match = False
                
        if match and filters.get('date_from'):
            dt = parse_timestamp(txn.get('TIMESTAMP', ''))
            dt_from = parse_timestamp(filters['date_from'])
            if dt and dt_from and dt < dt_from:
                match = False
                
        if match and filters.get('date_to'):
            dt = parse_timestamp(txn.get('TIMESTAMP', ''))
            dt_to = parse_timestamp(filters['date_to'])
            if dt and dt_to and dt > dt_to:
                match = False
                
        if match and filters.get('amount_min') is not None:
            amt_str = txn.get('AMOUNT', '').replace(' INR', '').replace(' USD', '').replace(',', '')
            try:
                amt = float(amt_str) if amt_str else 0.0
                if amt < float(filters['amount_min']):
                    match = False
            except ValueError:
                match = False
                
        if match and filters.get('amount_max') is not None:
            amt_str = txn.get('AMOUNT', '').replace(' INR', '').replace(' USD', '').replace(',', '')
            try:
                amt = float(amt_str) if amt_str else 0.0
                if amt > float(filters['amount_max']):
                    match = False
            except ValueError:
                match = False
                
        if match:
            filtered.append(txn)
            
    return filtered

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

def retrieve_data(query: Dict[str, Any]) -> Dict[str, Any]:
    """
    Function: retrieve_data
    ----------------------
    Why it exists: The core engine of Layer 2. It orchestrates the whole retrieval workflow:
                   checks safety scopes, reads source logs, performs intersection filtering,
                   maps errors, processes custom intents, handles deduplication, and creates
                   detailed audit diagnostics.
    """
    sources = query.get('sources', [])
    filters = query.get('filters', {})
    intent = query.get('intent', '')
    output_type = query.get('output_type', 'detail')
    
    base_dir = Path(__file__).parent
    
    audit = {
        "files_read": [],
        "rows_scanned": {},
        "rows_returned": {}
    }
    
    # SAFETY GUARD: Prevent full log dumping for broad queries
    has_meaningful_filter = False
    if isinstance(filters, dict):
        for k, v in filters.items():
            if v is not None and v != "" and v != []:
                has_meaningful_filter = True
                break
                
    intent_specific_condition = intent in ['timeout_then_success']
    
    if not has_meaningful_filter and not intent_specific_condition:
        return {
            "success": False,
            "matched_txn_count": 0,
            "data": {},
            "audit": audit,
            "message": "Your query is too broad. Please add a transaction ID, status, date range, provider, user, or another filter."
        }
    
    data = {}
    
    # Base dataset sizes for audit logs if requested
    transactions_all = []
    if 'transactions' in sources or filters or intent == 'timeout_then_success':
        filepath = base_dir / 'transactions.log'
        transactions_all = load_transactions(filepath)
        audit["files_read"].append('transactions.log')
        audit["rows_scanned"]["transactions"] = len(transactions_all)
        
    prov_rows_all = []
    if 'provider_responses' in sources or intent == 'timeout_then_success':
        filepath = base_dir / 'provider_responses.log'
        prov_rows_all = load_provider_responses(filepath)
        if 'provider_responses.log' not in audit["files_read"]:
            audit["files_read"].append('provider_responses.log')
            audit["rows_scanned"]["provider_responses"] = len(prov_rows_all)
            
    perf_rows_all = []
    if 'perf_metrics' in sources:
        filepath = base_dir / 'perf_metrics.log'
        perf_rows_all = load_perf_metrics(filepath)
        audit["files_read"].append('perf_metrics.log')
        audit["rows_scanned"]["perf_metrics"] = len(perf_rows_all)

    # Filtering Logic based on intent and filters
    filtered_txns = filter_transactions(transactions_all, filters)
    valid_txn_ids = get_txn_ids(filtered_txns)
    
    if not valid_txn_ids and filters.get('txn_id'):
        valid_txn_ids.add(filters['txn_id'].upper())
        
    if intent == 'timeout_then_success':
        timeout_txns = set()
        success_txns = set()
        
        # Check transactions
        for t in transactions_all:
            tid = t.get('TXN_ID', '').upper()
            status = t.get('STATUS', '')
            if status == 'TIMEOUT':
                timeout_txns.add(tid)
            if status == 'SUCCESS':
                success_txns.add(tid)
                
        # Check provider responses
        for p in prov_rows_all:
            tid = p.get('TXN_ID', '').upper()
            status = p.get('RESP_CODE', '')
            if status == '408': # HTTP timeout
                timeout_txns.add(tid)
            if status == '200':
                success_txns.add(tid)
                
        valid_txn_ids = timeout_txns.intersection(success_txns)
        # Update filtered_txns to only include these IDs
        filtered_txns = [t for t in transactions_all if t.get('TXN_ID', '').upper() in valid_txn_ids]

    # Populate returning data and audit stats
    seen_error_codes = set()
    
    if 'transactions' in sources:
        data['transactions'] = filtered_txns
        audit["rows_returned"]["transactions"] = len(filtered_txns)
        for t in filtered_txns:
            if t.get('STATUS'):
                seen_error_codes.add(t['STATUS'])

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
        
    if 'error_codes' in sources:
        filepath = base_dir / 'error_codes.json'
        error_data = load_error_codes(filepath)
        audit["files_read"].append('error_codes.json')
        audit["rows_scanned"]["error_codes"] = len(error_data.get('error_codes', []))
        
        filtered_errors = filter_error_codes(error_data, seen_error_codes)
        data['error_codes'] = filtered_errors
        audit["rows_returned"]["error_codes"] = len(filtered_errors.get('error_codes', []))
        
    matched_txn_count = len(valid_txn_ids)
    
    if matched_txn_count == 0:
        return {
          "success": True,
          "matched_txn_count": 0,
          "data": {},
          "message": "No matching records found."
        }
        
    # Formatting output types
    if output_type == 'count':
        data = {}
    elif output_type in ['list', 'summary']:
        if 'transactions' in data:
            unique_txns = {}
            for t in data['transactions']:
                tid = t.get('TXN_ID', '').upper()
                unique_txns[tid] = t # Maintains the latest status
            data['transactions'] = list(unique_txns.values())
            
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
    """This lets developers test Layer 2 by itself using a test search query."""
    parser = argparse.ArgumentParser(description="Test Layer 2 Data Retrieval.")
    parser.add_argument("--json", type=str, help="Optional raw JSON string input.")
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
        
    result = retrieve_data(query)
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
