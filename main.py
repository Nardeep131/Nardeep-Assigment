"""
Main Program: WisiPay AI Transaction Assistant
----------------------------------------------
This is the starting point (entry point) of the application.
It orchestrates the entire flow by calling Layer 1, Layer 2, and Layer 3 sequentially.
It reads user inputs via a continuous chat loop and prints the AI's final answer.
"""

import argparse
import sys
from layer1 import generate_query
from layer2 import retrieve_data
from layer3 import generate_answer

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
            retrieved_data = retrieve_data(query_json)
            if verbose:
                # Print debug diagnostic statistics (files read, scanned rows vs returned rows)
                audit = retrieved_data.get("audit", {})
                print(f"[Verbose] Layer 2 Audit Info:")
                print(f"  Files Read: {audit.get('files_read', [])}")
                print(f"  Rows Scanned: {audit.get('rows_scanned', {})}")
                print(f"  Rows Returned: {audit.get('rows_returned', {})}")
                print(f"  Matched Txn Count: {retrieved_data.get('matched_txn_count', 0)}\n")
            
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
                # Otherwise, send retrieved facts to Layer 3 for natural language formatting
                answer = generate_answer(question, retrieved_data, verbose)
                print("Assistant:\n")
                print(answer)
                print("\n" + "-" * 50)
        except Exception:
            print("Sorry, something went wrong while processing your request.")
            print("\n" + "-" * 50)

if __name__ == "__main__":
    main()
