"""
Layer 3: Answering the Question (Response Generator)
-----------------------------------------------------
This part looks at the original question and the filtered data found by Layer 2.
It builds a prompt instruction telling the local AI (Ollama) to write a clear,
human-like answer using ONLY the factual data retrieved, preventing hallucinations.
"""

import json
import requests
import argparse
import sys
from typing import Dict, Any

# --- configuration settings ---
# OLLAMA_URL: Local address to communicate with Ollama's service API.
OLLAMA_URL = "http://localhost:11434/api/generate"

# MODEL_NAME: The model identifier we are targeting for text generation.
MODEL_NAME = "gemma4:31b-cloud"

# TIMEOUT_SECONDS: Maximum time wait boundary before we abort the connection.
TIMEOUT_SECONDS = 30

def call_ollama(prompt: str) -> str:
    """
    Function: call_ollama
    --------------------
    Why it exists: Sends the formulated instructions (system rules, user question, data)
                   to Ollama and receives the parsed natural language text response.
    
    Parameters:
        - prompt: The formatted prompt containing instructions and context.
        
    Returns:
        - The clean generated answer as a string.
    """
    payload = {
        "model": MODEL_NAME,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.0 # Set to 0.0 to prevent creative liberties/hallucinations
        }
    }
    
    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=TIMEOUT_SECONDS)
        response.raise_for_status()
        data = response.json()
        return data.get("response", "").strip()
    except requests.exceptions.Timeout:
        raise RuntimeError(f"Ollama API request timed out after {TIMEOUT_SECONDS} seconds.")
    except requests.exceptions.RequestException as e:
        raise RuntimeError(f"Ollama API request failed: {e}")

def build_response_prompt(user_question: str, retrieved_data: Dict[str, Any], verbose: bool = False) -> str:
    """
    Function: build_response_prompt
    -------------------------------
    Why it exists: Packages the user's natural language question and Layer 2's structured
                   data output into a prompt instructions template for the LLM.
    
    Parameters:
        - user_question: The original question entered by the user.
        - retrieved_data: The filtered subset of logs outputted from Layer 2.
        - verbose: Boolean indicator. If false, tells the LLM not to expose internal logs/audit data.
        
    Returns:
        - A fully formatted instructions prompt string.
    """
    # Format the dictionary retrieved from Layer 2 into a pretty-printed JSON string
    data_json = json.dumps(retrieved_data, indent=2)
    
    # Conditionally set internal log visibility rule based on verbose setting
    verbose_rule = "- Do not expose internal audit information.\n" if not verbose else ""
    
    prompt = f"""You are the Layer 3 Response Generator for WisiPay.
Your task is to answer the user's question using ONLY the filtered data provided below.

RULES:
- Use only the JSON data provided. Do not mention data that is not present.
- Do not hallucinate names, amounts, dates, providers, or reasons.
- If 'matched_txn_count' is 0, reply clearly that you could not find matching data for this question.
- If error_codes are present, explain the meaning in simple language to the user.
- If perf_metrics are present, mention latency, retry count, or HTTP status only if available and relevant.
- Keep the answer short, accurate, and user-friendly.
- Do not output JSON to the user unless explicitly asked.
{verbose_rule}- No markdown tables unless they are highly useful for formatting.

User Question: {user_question}

Retrieved Data:
{data_json}

Answer:"""
    return prompt

def generate_answer(user_question: str, retrieved_data: Dict[str, Any], verbose: bool = False) -> str:
    """
    Function: generate_answer
    -------------------------
    Why it exists: The main orchestrator of Layer 3. It checks if there are matches,
                   handles too-broad queries and no-match queries, calls the prompt generator,
                   and runs Ollama for the final natural language answer.
    
    Parameters:
        - user_question: Original user input.
        - retrieved_data: Dict returned by retrieve_data in Layer 2.
        - verbose: Boolean configuration parameter.
        
    Returns:
        - The final user-facing text answer.
    """
    # Handle zero matching results or broad blocked queries immediately without invoking LLM
    if retrieved_data.get("matched_txn_count", 0) == 0:
        if not retrieved_data.get("success", True):
            return retrieved_data.get("message", "Your query is too broad.")
        return "I could not find matching data for this question."
        
    # Construct the instruction prompt containing the facts
    prompt = build_response_prompt(user_question, retrieved_data, verbose)
    # Generate the text from Ollama
    answer = call_ollama(prompt)
    return answer

def main():
    """
    Function: main
    -------------
    Why it exists: Allows developers to test Layer 3 response styling in isolation.
    """
    parser = argparse.ArgumentParser(description="Test Layer 3 Response Generation.")
    parser.add_argument("question", type=str, help="The user question.")
    parser.add_argument("--data", type=str, required=True, help="JSON string of retrieved data from Layer 2.")
    
    args = parser.parse_args()
    
    try:
        retrieved_data = json.loads(args.data)
        answer = generate_answer(args.question, retrieved_data)
        print("\nFinal Answer:")
        print(answer)
    except json.JSONDecodeError:
        print("Error: The provided data is not a valid JSON string.", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
