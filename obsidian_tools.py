# obsidian_tools.py
# This is the definitive, correct version for the async Morpheus agent.
# It uses API Key authentication and handles HTTPS connections correctly.

import os
import httpx
from urllib.parse import quote
from dotenv import load_dotenv
from typing import List, Optional, Dict

# Load environment variables
load_dotenv()

# --- Configuration and Helpers ---

def _get_obsidian_config() -> (str, str):
    """Gets Obsidian API configuration from environment variables."""
    api_url = os.getenv("OBSIDIAN_API_URL") # We now expect HTTPS here
    api_key = os.getenv("OBSIDIAN_API_KEY")
    if not api_url or not api_key:
        raise ValueError("CRITICAL ERROR: OBSIDIAN_API_URL and OBSIDIAN_API_KEY must be set in your .env file.")
    return api_url, api_key

def _get_api_headers() -> Dict[str, str]:
    """Returns the required authorization headers for the API."""
    _, api_key = _get_obsidian_config()
    return {"Authorization": f"Bearer {api_key}"}

# --- Asynchronous Agent Tools ---

async def write_obsidian_note(note_path: str, content: str) -> bool:
    """Creates or overwrites a note in Obsidian using the PUT method."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()
    headers["Content-Type"] = "text/markdown"
    url = f"{API_URL}/vault/{quote(note_path, safe='/')}"

    try:
        async with httpx.AsyncClient(verify=False) as client: # verify=False is critical
            response = await client.put(url, headers=headers, content=content.encode('utf-8'), timeout=10.0)
            response.raise_for_status()
            return True
    except httpx.RequestError as e:
        print(f"Error writing to Obsidian note '{note_path}': {e}")
        return False

async def append_obsidian_note(note_path: str, content_to_append: str) -> bool:
    """Appends content to an existing note in Obsidian using the POST method."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()
    headers["Content-Type"] = "text/plain"
    url = f"{API_URL}/vault/{quote(note_path, safe='/')}"
    content = f"\n{content_to_append}"

    try:
        async with httpx.AsyncClient(verify=False) as client: # verify=False is critical
            response = await client.post(url, headers=headers, content=content.encode('utf-8'), timeout=10.0)
            response.raise_for_status()
            return True
    except httpx.RequestError as e:
        print(f"Error appending to Obsidian note '{note_path}': {e}")
        return False

async def write_obsidian_binary(note_path: str, data: bytes, content_type: str = "application/octet-stream") -> bool:
    """Writes raw bytes (e.g. an image) to a path inside the vault via the
    Local REST API. Works regardless of whether the vault's filesystem is
    reachable from this machine, so it's the right way to store generated
    images when Morpheus runs on a different host than Obsidian."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()
    headers["Content-Type"] = content_type
    url = f"{API_URL}/vault/{quote(note_path, safe='/')}"

    try:
        async with httpx.AsyncClient(verify=False) as client:
            response = await client.put(url, headers=headers, content=data, timeout=30.0)
            response.raise_for_status()
            return True
    except httpx.RequestError as e:
        print(f"Error writing binary file to Obsidian '{note_path}': {e}")
        return False


async def read_obsidian_note(note_path: str) -> Optional[str]:
    """Reads the content of a note from Obsidian."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()
    url = f"{API_URL}/vault/{quote(note_path, safe='/')}"

    try:
        async with httpx.AsyncClient(verify=False) as client: # verify=False is critical
            response = await client.get(url, headers=headers, timeout=10.0)
            if response.status_code == 404:
                raise FileNotFoundError(f"Note '{note_path}' not found.")
            response.raise_for_status()
            return response.text
    except Exception as e:
        print(f"Error reading Obsidian note '{note_path}': {e}")
        raise

async def search_obsidian(query: str) -> Optional[str]:
    """Searches the Obsidian vault for a given query."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()
    url = f"{API_URL}/search/data?query={quote(query)}"

    try:
        async with httpx.AsyncClient(verify=False) as client: # verify=False is critical
            response = await client.get(url, headers=headers, timeout=20.0)
            response.raise_for_status()
            results = response.json()
            if not results:
                return f"No search results found for '{query}'."

            formatted_results = [f"- {item['filename']}: {item.get('context', 'No context preview.')}" for item in results[:5]]
            return "\n".join(formatted_results)

    except httpx.RequestError as e:
        return f"Failed to perform search due to a connection error: {e}"

async def _list_obsidian_files_via_api(subfolder: Optional[str] = None) -> List[str]:
    """Lists .md files via the Local REST API (used when the vault's filesystem
    path is not reachable, e.g. Morpheus running on a remote server while
    Obsidian runs on the user's machine, reached through OBSIDIAN_API_URL)."""
    API_URL, _ = _get_obsidian_config()
    headers = _get_api_headers()

    async def _walk(client: httpx.AsyncClient, path: str) -> List[str]:
        encoded = quote(path, safe='/')
        url = f"{API_URL}/vault/{encoded}/" if path else f"{API_URL}/vault/"
        response = await client.get(url, headers=headers, timeout=10.0)
        response.raise_for_status()
        entries = response.json().get("files", [])

        results = []
        for entry in entries:
            full_path = f"{path}/{entry}" if path else entry
            if entry.endswith("/"):
                results.extend(await _walk(client, full_path.rstrip("/")))
            elif entry.endswith(".md"):
                results.append(full_path)
        return results

    async with httpx.AsyncClient(verify=False) as client:
        return await _walk(client, subfolder or "")


async def list_obsidian_files(subfolder: Optional[str] = None) -> List[str]:
    """Lists all .md files in the Obsidian vault or a specific subfolder.

    Prefers direct filesystem access (OBSIDIAN_VAULT_PATH); falls back to the
    Local REST API when that path isn't valid on this machine.
    """
    OBSIDIAN_VAULT_PATH = os.getenv("OBSIDIAN_VAULT_PATH")
    if OBSIDIAN_VAULT_PATH and os.path.isdir(OBSIDIAN_VAULT_PATH):
        search_path = os.path.join(OBSIDIAN_VAULT_PATH, subfolder) if subfolder else OBSIDIAN_VAULT_PATH
        if not os.path.isdir(search_path):
            return []

        md_files = []
        for root, _, files in os.walk(search_path):
            for file in files:
                if file.endswith(".md"):
                    full_path = os.path.join(root, file)
                    relative_path = os.path.relpath(full_path, OBSIDIAN_VAULT_PATH)
                    md_files.append(relative_path)
        return md_files

    try:
        return await _list_obsidian_files_via_api(subfolder)
    except Exception as e:
        print(f"Error listing Obsidian files via API (subfolder='{subfolder}'): {e}")
        return []
