# advance_knowledge_inyector.py
"""
This script provides a command-line interface to inject knowledge from various file formats
(PDF, TXT, MD) into the Morpheus agent's memory (Qdrant vector database).
"""

import os
import sys
import argparse
import asyncio
import aioconsole
from dotenv import load_dotenv
from qdrant_client import QdrantClient
from mistralai import Mistral

# Add the parent directory to the Python path to allow imports from the root folder
cwd = os.getcwd()
parent_dir = os.path.dirname(cwd)
if parent_dir not in sys.path:
    sys.path.append(parent_dir)

# --- LOCAL MODULES ---
from rag_mistral_newest import learn_from_pdf, learn_from_files
from morpheus_utils import Colors, print_colored

# --- CONFIGURATION ---
load_dotenv()
MISTRAL_API_KEY = os.getenv("MISTRAL_API_KEY")
VECTOR_DB_PATH = "/mnt/ssd/owl_project/examples/agent_memory/morpheus_vectordb/"
COLLECTION_NAME = "morpheus_files_collection"

async def process_files(file_paths: list, rag_clients: dict):
    """Processes a list of files for knowledge injection."""
    print_colored(f"Initializing knowledge injection for {len(file_paths)} file(s)...", Colors.HEADER)
    for file_path in file_paths:
        print_colored(f"\nProcessing file: {file_path}", Colors.CYAN)
        
        if not os.path.exists(file_path):
            print_colored(f"⚠️  Warning: File not found at '{file_path}'. Skipping.", Colors.YELLOW)
            continue

        result = ""
        try:
            if file_path.lower().endswith(".pdf"):
                result = await learn_from_pdf(file_path, **rag_clients)
            elif file_path.lower().endswith((".txt", ".md")):
                result = await learn_from_files([file_path], **rag_clients)
            else:
                result = f"⚠️  Unsupported file type: {os.path.basename(file_path)}. Skipping."
        except Exception as e:
            result = f"❌ A critical error occurred while processing '{file_path}': {e}"

        if "✅" in result:
            print_colored(result, Colors.GREEN)
        elif "⚠️" in result:
            print_colored(result, Colors.YELLOW)
        else:
            print_colored(result, Colors.RED)

async def main():
    """
    Main function to parse arguments and process files, or show an interactive menu.
    """
    parser = argparse.ArgumentParser(
        description="Inject knowledge into Morpheus's memory from PDF, TXT, or MD files."
    )
    parser.add_argument(
        "files",
        metavar="FILE",
        type=str,
        nargs="*",
        help="One or more file paths to process. If not provided, an interactive menu will be shown."
    )
    args = parser.parse_args()

    if not MISTRAL_API_KEY:
        print_colored("❌ MISTRAL_API_KEY is not set. Please check your .env file.", Colors.RED)
        return

    qdrant_client = QdrantClient(url="http://localhost:6333")
    mistral_client = Mistral(api_key=MISTRAL_API_KEY)
    
    rag_clients = {"mistral_client": mistral_client, "qdrant_client": qdrant_client}

    if args.files:
        await process_files(args.files, rag_clients)
    else:
        while True:
            print_colored("\n--- Knowledge Injector Menu ---", Colors.HEADER)
            print("1. Inject knowledge from file(s)")
            print("2. Exit")
            
            try:
                choice = await aioconsole.ainput("Select an option: ")
            except (EOFError, KeyboardInterrupt):
                print_colored("\nExiting...", Colors.YELLOW)
                break

            if choice == '1':
                try:
                    paths_input = await aioconsole.ainput("Enter file path(s) separated by spaces: ")
                    file_paths = paths_input.strip().split()
                    if file_paths:
                        await process_files(file_paths, rag_clients)
                    else:
                        print_colored("No file paths entered.", Colors.YELLOW)
                except (EOFError, KeyboardInterrupt):
                    print_colored("\nReturning to menu...", Colors.YELLOW)
                    continue
            elif choice == '2':
                break
            else:
                print_colored("Invalid option. Please try again.", Colors.RED)

    print_colored("\nKnowledge injection process complete.", Colors.HEADER)

if __name__ == "__main__":
    asyncio.run(main())
