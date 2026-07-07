"""
Layer 1: Understanding the User's Question (Intent Parsing)
------------------------------------------------------------
This module takes a natural language question (e.g., "Why did TXN10001 fail?")
and uses a local LLM (Ollama) to extract the user's intent, relevant sources,
and filter criteria (like Transaction IDs, dates, and amounts) into a clean,
structured JSON format that Layer 2 can process.
"""

import json
import re
import argparse
import requests
import sys
from typing import Dict, Any

# --- configuration settings ---
# OLLAMA_URL: The web address where our local Large Language Model service is running.
OLLAMA_URL = "http://localhost:11434/api/generate"

# MODEL_NAME: The specific name of the local model we are using for parsing.
MODEL_NAME = "gemma4:31b-cloud"         

# TIMEOUT_SECONDS: Maximum time (in seconds) we will wait for the local LLM to reply.
TIMEOUT_SECONDS = 30

# --- prompt template ---
# This template instructs the LLM exactly how to act. It acts as a translator,
# showing the LLM the JSON structure it MUST return and providing rules/examples.
PROMPT_TEMPLATE = """You are a query intent parser. Your only job is to convert a natural language question into a structured JSON query.
Do NEVER answer the user's question. Do NEVER hallucinate transaction information. Return ONLY valid JSON matching the exact schema below.

JSON Schema:
{{
  "intent": "string",
  "filters": {{
    "txn_id": null,        <-- Exact Transaction ID to look up (e.g. "TXN10039")
    "initiator": null,     <-- Name or partial name of the payment sender
    "beneficiary": null,   <-- Name or partial name of the payment receiver
    "status": null,        <-- Transaction or error status (e.g. "FAILED", "F402", or a list)
    "date_from": null,     <-- Start of date range (format: "YYYY-MM-DD")
    "date_to": null,       <-- End of date range (format: "YYYY-MM-DD")
    "amount_min": null,    <-- Minimum transaction amount (numeric)
    "amount_max": null     <-- Maximum transaction amount (numeric)
  }},
  "sources": [],
  "output_type": "count | list | summary | detail"
}}

Supported Intents: lookup_transaction, count_transactions, explain_error, timeout_then_success, count_failures, list_transactions, summary_report
Allowed Sources: transactions, provider_responses, perf_metrics, error_codes

Rules:
- Identify the correct intent.
- Determine the correct sources based on the required information.
- Extract any mentioned filters (txn_id, initiator, beneficiary, status, date_from, date_to, amount_min, amount_max).
  Filters are the search constraints — leave any filter as null if the user did not mention it.
- the value of status can be only this values: 'SUCCESS', 'FAILED', 'PENDING', 'REVERSED', 'ACKNOWLEDGED', 'TIMEOUT', 'UNKNOWN', 'DECLINED', 'F400', 'F402', 'F403' use array.
- If the question asks for a count, set "output_type" to "count".
- If the question asks to list, set "output_type" to "list".
- If asking why something failed, intent is "explain_error" and sources should likely be ["transactions", "provider_responses", "perf_metrics", "error_codes"].
- If asking about timed out but eventually succeeded, intent is "timeout_then_success" and sources are ["transactions", "provider_responses", "perf_metrics"].
- If the question uses words like "fraud", "blocked", "flagged", "suspicious", or "fraud detection", set "status" filter to ["F403"] and sources to ["transactions", "provider_responses", "error_codes"].
- If asking about "transaction limit", "daily limit", "transfer limit", "limit exceeded", "exceeds limit", "over the limit", or similar limit/cap language, set "status" filter to ["F402"] and sources to ["transactions", "error_codes"].
- If asking about "USD" or currency issues, set "status" filter to ["F400"] and sources to ["transactions", "provider_responses", "error_codes"].
- If the question cannot be mapped to any known intent, still return valid JSON with intent set to "unsupported_query" and all filters as null.
- If asking about self-transfers (sender == receiver) or missing amount fields, use intent "list_transactions" with the appropriate name filters.

Few-Shot Examples:
Q: How many unique transaction IDs are recorded in the system between May 1 and May 4, 2026?
{{
  "intent": "count_transactions",
  "filters": {{"date_from": "2026-05-01", "date_to": "2026-05-04", "txn_id": null, "initiator": null, "beneficiary": null, "status": null, "amount_min": null, "amount_max": null}},
  "sources": ["transactions"],
  "output_type": "count"
}}

Q: What is the final status of TXN10006, and what concern does it raise?
{{
  "intent": "lookup_transaction",
  "filters": {{"txn_id": "TXN10006", "initiator": null, "beneficiary": null, "status": null, "date_from": null, "date_to": null, "amount_min": null, "amount_max": null}},
  "sources": ["transactions", "provider_responses", "perf_metrics", "error_codes"],
  "output_type": "detail"
}}

Q: Show me all fraud or blocked transactions.
{{
  "intent": "list_transactions",
  "filters": {{"txn_id": null, "initiator": null, "beneficiary": null, "status": ["F403"], "date_from": null, "date_to": null, "amount_min": null, "amount_max": null}},
  "sources": ["transactions", "provider_responses", "error_codes"],
  "output_type": "list"
}}

Q: Give me a breakdown of all Rohan Mehta transactions.
{{
  "intent": "list_transactions",
  "filters": {{"txn_id": null, "initiator": "Rohan Mehta", "beneficiary": null, "status": null, "date_from": null, "date_to": null, "amount_min": null, "amount_max": null}},
  "sources": ["transactions"],
  "output_type": "list"
}}

Question: {question}
"""

def extract_json(text: str) -> Dict[str, Any]:
    """
    Function: extract_json
    ---------------------
    Why it exists: The LLM might return extra chat text or markdown wrapper code blocks.
                   This function acts as a filter to extract only the actual JSON structure.
    
    Parameters:
        - text: The raw text string received from the LLM.
        
    Returns:
        - A Python dictionary containing the parsed JSON data.
    """
    try:
        # Step 1: Attempt to parse the whole string directly. If it is already clean JSON, this works.
        return json.loads(text)
    except json.JSONDecodeError:
        pass
        
    # Step 2: If direct parsing fails, use Regular Expressions (Regex) to search for curly braces {...}.
    # re.DOTALL makes sure '.' matches newlines as well.
    match = re.search(r'\{.*\}', text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError as e:
            raise ValueError(f"Failed to parse extracted JSON: {e}")
            
    # Step 3: If no curly braces were found, raise an error.
    raise ValueError("No JSON object found in the response")

def call_ollama(prompt: str) -> str:
    """
    Function: call_ollama
    --------------------
    Why it exists: Connects to the local Ollama API to send our customized instructions (prompt)
                   and retrieve the generated response.
    
    Parameters:
        - prompt: The formatted instruction containing the rules and user's question.
        
    Returns:
        - The raw text response generated by the local LLM.
    """
    # Define the payload (request structure) required by Ollama
    payload = {
        "model": MODEL_NAME,      # Specify which LLM model to run
        "prompt": prompt,         # The instructions + user question
        "stream": False,          # Request the full response at once (no streaming chunk-by-chunk)
        "options": {
            "temperature": 0.0    # Set to 0.0 for maximum consistency and deterministic output
        }
    }
    
    try:
        # Send a POST request to Ollama's local URL with our payload
        response = requests.post(OLLAMA_URL, json=payload, timeout=TIMEOUT_SECONDS)
        
        # Raise an exception if the HTTP request returned an unsuccessful status code (e.g., 404, 500)
        response.raise_for_status()
        
        # Parse the JSON response and extract the 'response' text field
        data = response.json()
        return data.get("response", "")
    except requests.exceptions.Timeout:
        raise RuntimeError(f"Ollama API request timed out after {TIMEOUT_SECONDS} seconds.")
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"Ollama API request failed: {e}")

def generate_query(question: str) -> Dict[str, Any]:
    """
    Function: generate_query
    ------------------------
    Why it exists: The main coordination point of Layer 1. It plugs the user's natural language question
                   into the prompt template, calls Ollama, and converts the text answer into a clean Python dictionary.
    
    Parameters:
        - question: The natural language question typed by the user.
        
    Returns:
        - A validated Python dictionary matching the required Query JSON schema.
    """
    # Insert the user's question into the PROMPT_TEMPLATE
    prompt = PROMPT_TEMPLATE.format(question=question)
    
    # Get the raw string answer from the local LLM
    raw_response = call_ollama(prompt)
    
    try:
        # Extract and parse the JSON from the LLM's response
        query_json = extract_json(raw_response)
        
        # Basic validation: ensure all three required root properties exist in the dictionary
        # Validate that the parsed JSON contains the three required root keys.
        # 'filters' must always be present so Layer 2 knows what constraints to apply.
        # An absent 'filters' key would cause Layer 2 to crash with a KeyError.
        if "intent" not in query_json or "filters" not in query_json or "sources" not in query_json:
            raise ValueError("Parsed JSON does not match the required schema.")
            
        return query_json
    except Exception as e:
        raise RuntimeError(f"Failed to generate valid query: {e}\nRaw response: {raw_response}")

def main():
    """
    Function: main
    -------------
    Why it exists: Allows developers to test Layer 1 independently directly from the terminal.
                   (Example: python layer1.py "How many transactions failed?")
    """
    # Set up command-line argument parser
    parser = argparse.ArgumentParser(description="Convert a natural language question into a structured JSON query.")
    parser.add_argument("question", type=str, help="The natural language question to parse.")
    
    args = parser.parse_args()
    
    try:
        # Run the intent parser logic on the question
        result = generate_query(args.question)
        # Print the resulting JSON structure beautifully
        print(json.dumps(result, indent=2))
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()