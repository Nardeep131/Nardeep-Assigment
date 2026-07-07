"""
Main Program: WisiPay AI Transaction Assistant
----------------------------------------------
This is the starting point (entry point) of the application.
It orchestrates the entire flow by calling Layer 1, Layer 2, and Layer 3 sequentially.
It reads user inputs via a continuous chat loop and prints the AI's final answer.
"""

import argparse
import sys
import traceback
import os
import datetime
from layer1 import generate_query
from layer2 import retrieve_data
from layer3 import generate_answer

# Path where developer error logs are written.
# End users never see this file, but developers can open it to debug real errors.
ERROR_LOG_FILE = os.path.join(os.path.dirname(__file__), 'error_log.txt')


def log_error_to_file(question: str, exc: Exception) -> None:
    """
    Function: log_error_to_file
    ---------------------------
    FIX #4 — Write real errors to error_log.txt so developers can debug.

    Why it exists:
        The old code silently swallowed exceptions (just printed a friendly message).
        In verbose mode you could see the exception, but there was no persistent record.
        This function appends a timestamped entry to error_log.txt every time
        an unexpected error occurs, so developers can review it later.
    """
    try:
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with open(ERROR_LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(f"\n{'='*60}\n")
            f.write(f"Timestamp : {timestamp}\n")
            f.write(f"Question  : {question}\n")
            f.write(f"Exception : {type(exc).__name__}: {exc}\n")
            f.write("Traceback :\n")
            f.write(traceback.format_exc())
    except Exception:
        # If writing the log itself fails, we do not want to crash the main loop.
        pass


def main():
    """
    Function: main
    -------------
    Why it exists: Runs the central interactive terminal loop. It handles the argparse flag
                   for verbose diagnostics, processes the chat session, and links all 
                   three modular layers together.
    """
    # Parse CLI flags (like --verbose to display debug details)
    parser = argparse.ArgumentParser(description="WisiPay AI Transaction Assistant")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose/debug mode")
    args = parser.parse_args()
    verbose = args.verbose

    # Print the welcome interface banner
    print("=========================================")
    print("      WisiPay AI Transaction Assistant")
    print("=========================================\n")
    print("Type your question below.")
    print("Type 'exit' or 'quit' to close the application.")
    print("\n" + "-" * 50)
    
    # Run the infinite loop to read and answer questions continuously
    while True:
        try:
            print()
            # Ask the user for their question
            question = input("You: ").strip()
        except EOFError:
            print("\n\nThank you for using WisiPay AI Assistant.\nGoodbye!")
            break
        except KeyboardInterrupt:
            print("\n\nThank you for using WisiPay AI Assistant.\nGoodbye!")
            break
            
        # Exit rules
        if question.lower() in ['exit', 'quit', 'bye']:
            print("\nThank you for using WisiPay AI Assistant.\nGoodbye!")
            break
            
        # Empty input safeguard
        if not question:
            print("\nPlease enter a valid question.")
            continue
            
        print("\nProcessing your request...\n")
        
        try:
            # -------------------------------------------------------------
            # STEP 1: Layer 1 - Intent Parsing
            # -------------------------------------------------------------
            # Translates the plain text question into a structured JSON query dict
            query_json = generate_query(question)
            if verbose:
                print(f"[Verbose] Layer 1 Query JSON:\n{query_json}\n")
            
            # -------------------------------------------------------------
            # STEP 2: Layer 2 - Data Retrieval
            # -------------------------------------------------------------
            # Uses the parsed JSON filters to load and search the local log files
            # FIX #3: pass verbose into Layer 2 so it can print debug info internally
            retrieved_data = retrieve_data(query_json, verbose=verbose)
            if verbose:
                # Print audit summary after Layer 2 has already printed its internals
                audit = retrieved_data.get("audit", {})
                print(f"[Verbose] Layer 2 Audit Summary:")
                print(f"  Files Read    : {audit.get('files_read', [])}")
                print(f"  Rows Scanned  : {audit.get('rows_scanned', {})}")
                print(f"  Rows Returned : {audit.get('rows_returned', {})}")
                print(f"  Matched Count : {retrieved_data.get('matched_txn_count', 0)}\n")
            
            # -------------------------------------------------------------
            # STEP 3: Layer 3 - Response Generation
            # -------------------------------------------------------------
            # Formulates the final plain text user-friendly response using the LLM
            if retrieved_data.get('matched_txn_count', 0) == 0:
                # If Layer 2 blocked the query or found nothing, print details immediately
                if not retrieved_data.get('success', True):
                    print(f"Assistant:\n\n{retrieved_data.get('message', 'Your query is too broad.')}")
                else:
                    print("No matching records were found for your query.")
                print("\n" + "-" * 50)
            else:
                # FIX #5 (unsupported intent guard): If Layer 1 produced an
                # "unsupported_query" intent, return a clear message immediately
                # instead of forwarding to Layer 3 which would give a wrong answer.
                if query_json.get('intent') == 'unsupported_query':
                    print("Assistant:\n")
                    print("Sorry, I don't know how to answer that type of question yet. "
                          "Please try asking about a specific transaction, status, user, or date range.")
                    print("\n" + "-" * 50)
                else:
                    # Otherwise, send retrieved facts to Layer 3 for natural language formatting
                    if verbose:
                        print(f"[Verbose] Layer 3 input — matched_txn_count: "
                              f"{retrieved_data.get('matched_txn_count', 0)}, "
                              f"data keys: {list(retrieved_data.get('data', {}).keys())}")
                    answer = generate_answer(question, retrieved_data, verbose)
                    print("Assistant:\n")
                    print(answer)
                    print("\n" + "-" * 50)
        except Exception as exc:
            # FIX #4: Always write the full error details to error_log.txt.
            # This way developers can inspect the real error even when the app
            # shows a friendly message to the end user.
            log_error_to_file(question, exc)

            if verbose:
                # In verbose mode, show the exception TYPE and MESSAGE in the terminal
                # so developers can debug without opening error_log.txt every time.
                print(f"[Verbose] EXCEPTION TYPE : {type(exc).__name__}")
                print(f"[Verbose] EXCEPTION MSG  : {exc}")
                traceback.print_exc()
            print("Sorry, something went wrong while processing your request.")
            print(f"(Developer tip: check error_log.txt for full details.)")
            print("\n" + "-" * 50)

if __name__ == "__main__":
    main()
