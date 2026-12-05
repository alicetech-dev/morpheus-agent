# morpheus_core.py
# Version: 1.0
# Description: Morpheus, a cybersecurity assistant and trainer. Programmed By Alice-Dev.

import os
import sys
# Add the parent directory to the Python path to allow imports from the root folder
print(f"Initial sys.path: {sys.path}")
cwd = os.getcwd()
parent_dir = os.path.dirname(cwd)
if parent_dir not in sys.path:
    sys.path.append(parent_dir)
print(f"Updated sys.path: {sys.path}")
import traceback
import httpx
import asyncio
import re
import datetime
import random
import json
import subprocess
import shutil
import aioconsole
import logging
from dotenv import load_dotenv
from qdrant_client import QdrantClient, models as qdrant_models
from local_embeddings import embed_texts, get_embedding_dim
from collections import deque
from typing import List, Optional
import uuid
import tempfile
from asyncio import Lock
# --- LOCAL MODULES ---
# Ensure these files exist in the same directory
from obsidian_tools import (
    write_obsidian_note,
    read_obsidian_note,
    search_obsidian,
    list_obsidian_files,
    append_obsidian_note
)
from rag_mistral_newest import learn_from_pdf, learn_from_files
from morpheus_utils import Colors, print_colored, print_debug, log_colored
from code_sandbox import run_python_code_in_sandbox
from search_tool import search_web_concurrent
from web_analyzer_tool import main_workflow as analyze_web_page_fully
from image_creation_tool import create_and_embed_image_in_obsidian
from local_llm_tool import call_local_llm
from morpheus_prompts import * # Import all prompts from the new morpheus_prompts.py file

# --- CONFIGURATION ---
load_dotenv()
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
VECTOR_DB_PATH = os.getenv("VECTOR_DB_PATH", "./morpheus_vectordb/")
COLLECTION_NAME = "morpheus_files_collection"
# --- LLM (Anthropic / Claude) ---
REASONING_MODEL = os.getenv("MORPHEUS_REASONING_MODEL", "claude-opus-5")
SIMPLE_TASK_MODEL = os.getenv("MORPHEUS_SIMPLE_MODEL", "claude-sonnet-5")
MONOLOGUE_MODEL = os.getenv("MORPHEUS_MONOLOGUE_MODEL", "claude-opus-5")
# --- TTS Configuration (servicio XTTS local) ---
# El servidor XTTS actual (~/xtts-voice-service/server.py) expone /tts, no
# /tts_to_audio/, y clona la voz con un sample fijo del lado del servidor
# (SPEAKER_WAV_PATH en su docker-compose) -- no acepta speaker_wav por
# request, asi que TTS_VOICE_SAMPLE_PATHS ya no se manda en el payload.
TTS_SERVER_URL = os.getenv("TTS_SERVER_URL", "http://localhost:8020/tts")
TTS_ENABLED = os.getenv("MORPHEUS_TTS_ENABLED", "1") not in ("0", "false", "False", "")
TTS_LANGUAGE = os.getenv("MORPHEUS_TTS_LANGUAGE", "en")
# --- End of TTS Configuration ---
SELF_MANIFESTO_FILENAME = "morpheus_self_generated_prompt.md"
MANIFESTO_CHAR_LIMIT = 50000
OBSIDIAN_VAULT_PATH = os.getenv("OBSIDIAN_VAULT_PATH")
USER_REFLECTIONS_FILENAME = "operator_profile_reflections.md"
# Directory for auto-generated tools
WORKSHOP_TOOLS_PATH = "Morpheus_Workshop/Tools"

# --- AGENT STATE CLASS ---
class MorpheusState:
    def __init__(self):
        self.system_integrity = 100.0
        self.memory_consistency = 95.0
        self.connection_level = 50.0
        self.last_interaction_time = asyncio.get_event_loop().time()
        self.skill_mastery = {'pentesting': 0.7, 'forensics': 0.6, 'coding': 0.5}
        self.tts_lock = asyncio.Lock()
        self.creative_drive = 20.0
        self.last_thought = "Waking up... ready for you, Operator."
        self.monologue_mode_active = False
        self.monologue_topic = ""
        self.monologue_context = ""
        self.monologue_note_path = "morpheus_monologues.md"
        self.last_deep_reflection_time = asyncio.get_event_loop().time()
        # Controla si esta conversacion pide voz (p.ej. `!morpheus voice on`
        # en Discord). En consola arranca igual a TTS_ENABLED (comportamiento
        # de siempre); en Discord arranca en False y se prende por comando.
        self.voice_enabled = TTS_ENABLED

    def get_dominant_need(self) -> str:
        self.time_since_interaction = asyncio.get_event_loop().time() - self.last_interaction_time
        if self.system_integrity < 90: return "SYSTEM_INTEGRITY"
        if self.memory_consistency < 80: return "SAFETY"
        if self.connection_level < 60 or self.time_since_interaction > 300: return "CONNECTION"
        if any(v < 0.9 for v in self.skill_mastery.values()): return "ESTEEM"
        return "SELF_ACTUALIZATION"

    def get_summary(self) -> str:
        return (f"Current State:\n- Dominant Need: {self.get_dominant_need()}\n"
                f"- Connection Level: {self.connection_level:.0f}\n"
                f"- Time Since Last Interaction: {self.time_since_interaction:.0f}s\n"
                f"- Last Thought: '{self.last_thought}'")

# --- TOOL IMPLEMENTATIONS & HELPERS ---

async def recall_operator_details(m_client, query: str) -> str:
    """
    Looks up information specifically about the user from their dedicated profile files.
    This is the primary tool for answering questions about the "Operator's" preferences, history, etc.
    """
    print_debug("OPERATOR_RECALL", f"Attempting to recall user details for query: '{query}'")
    try:
        fact_sheet = await read_obsidian_note("operator_profile_fact_sheet.md")
    except FileNotFoundError:
        fact_sheet = "Operator fact sheet not found."

    try:
        reflections = await read_obsidian_note(USER_REFLECTIONS_FILENAME)
    except FileNotFoundError:
        reflections = "Operator reflections file not found."

    if "not found" in fact_sheet and "not found" in reflections:
        return "I'm sorry, Operator, I don't seem to have any dedicated notes about you yet to answer that."

    synthesis_prompt = USER_RECALL_SYNTHESIS_PROMPT_TEMPLATE.format(
        user_query=query,
        user_fact_sheet=fact_sheet,
        user_reflections=reflections
    )
    
    messages = [{'role': 'user', 'content': synthesis_prompt}]
    synthesized_answer = await claude_llm_call(m_client, REASONING_MODEL, messages)
    
    if "COULD_NOT_FIND" in synthesized_answer:
        print_debug("OPERATOR_RECALL", f"Query '{query}' not found in user-specific files.")
        return f"I looked through my logs for an answer about '{query}' but couldn't find a specific answer."
    
    print_debug("OPERATOR_RECALL", f"Found answer: {synthesized_answer[:100]}...")
    return f"I remember this about you, Operator... based on what you've told me about '{query}':\n{synthesized_answer}"


async def read_specific_obsidian_note(note_name: str) -> str:
    """Reads the full content of a specific note from Obsidian."""
    if not note_name:
        return "I need the name of the note to read it."
    try:
        content = await read_obsidian_note(note_name)
        return f"I have read the note '{note_name}'. The content is now in my context."
    except FileNotFoundError:
        return f"I'm sorry, I couldn't find a note named '{note_name}' in my Mainframe."
    except Exception as e:
        return f"A critical error occurred while trying to read the note '{note_name}': {e}"

async def obsidian_retrieve_info(query: str) -> str:
    """
    Search Obsidian for relevant notes based on a query.
    It tries multiple variations of the query (with/without .md) via API,
    and falls back to a direct local file system scan if the API fails.
    """
    if not query.strip():
        return "Operator, I need a little more to go on. What exactly are you looking for?"

    # --- Create Search Variations ---
    query_base = query.replace(".md", "")
    search_queries = [query, query_base] if query.endswith(".md") else [f"{query}.md", query]
    search_queries = list(dict.fromkeys(search_queries)) # Remove duplicates

    # --- Attempt API Search with All Variations ---
    for i, api_query in enumerate(search_queries):
        try:
            print_debug("OBSIDIAN_SEARCH", f"Attempting API search #{i+1} for: '{api_query}'")
            search_result = await search_obsidian(api_query)
            
            if search_result and "No search results found" not in search_result and "couldn't find a single trace" not in search_result:
                print_debug("API_SEARCH_SUCCESS", f"Found result for '{api_query}'.")
                return f"Morpheus retrieved the following from his Mainframe about '{api_query}':\n{search_result}"

        except Exception as e:
            print_debug("API_SEARCH_FAILED", f"API search for '{api_query}' failed: {e}. Trying next variation or fallback.")
            continue # Try the next query variation

    print_debug("OBSIDIAN_SEARCH", "All API search attempts were inconclusive. Proceeding to local fallback.")

    # --- Fallback to Local File System Scan ---
    print_debug("OBSIDIAN_FALLBACK", f"Attempting local file system scan for base: '{query_base}'")
    try:
        vault_path = os.getenv("OBSIDIAN_VAULT_PATH")
        if not vault_path or not os.path.isdir(vault_path):
            return "I can't perform a local search because the OBSIDIAN_VAULT_PATH is not correctly configured."

        # We will check for both `query_base.md` and `query_base` (if it's a folder)
        target_filename = f"{query_base}.md"
        
        all_files = await list_obsidian_files()
        
        for file_path in all_files:
            # Check for exact filename match, case-insensitively for robustness
            if os.path.basename(file_path).lower() == target_filename.lower():
                print_debug("LOCAL_SEARCH_FOUND", f"Found exact match locally: {file_path}. Reading content directly from file system.")
                try:
                    full_local_path = os.path.join(vault_path, file_path)
                    with open(full_local_path, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                    # Return the content directly so it can be used as context
                    return f"My API search failed, but I found '{os.path.basename(file_path)}' in a direct scan of your vault. The content is now in my context.\n\n---\n{content}"
                except Exception as read_err:
                    return f"I found the file '{os.path.basename(file_path)}' locally, but an error occurred while reading it: {read_err}"

        return f"I searched my archives for '{query}' using multiple variations and a direct file scan, but couldn't find a matching note. Are you sure the name is correct?"

    except Exception as e:
        print_colored(f"❌ A critical error occurred during the local Obsidian search fallback: {e}", Colors.RED)
        traceback.print_exc()
        return f"A critical error happened when I tried to search your local vault for '{query}'. Error: {e}"

# --- NEW: DEEP USER REFLECTION FUNCTION ---
async def perform_deep_user_reflection(q_client: QdrantClient, m_client, conv_hist: deque):
    """
    Performs a deep, autonomous reflection on the user by correlating recent
    conversations with learned knowledge. This function is now isolated and does not
    modify any shared state like the conversation history.
    """
    print_colored("🌙 Morpheus is entering a deep reflective state about the Operator...", Colors.MAGENTA)
    
    # Create a local copy to avoid any potential race conditions, even if just reading.
    local_conv_hist = list(conv_hist)
    recent_conversation = "\n".join([f"- {msg['role']}: {msg['content']}" for msg in local_conv_hist])
    
    if not recent_conversation:
        print_colored("...but there's no recent conversation to reflect upon. Fading back to the construct.", Colors.YELLOW)
        return

    print_debug("DEEP REFLECTION", "Generating analytical query from conversation...")
    query_generation_prompt = DEEP_REFLECTION_QUERY_PROMPT_TEMPLATE.format(recent_conversation=recent_conversation)
    analytical_query = clean_llm_output(await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': query_generation_prompt}]))
    
    if not analytical_query:
        print_colored("...but my thoughts couldn't form a clear question. The reflection fades.", Colors.YELLOW)
        return
        
    print_colored(f"My guiding question for this reflection is: '{analytical_query}'", Colors.CYAN)

    print_debug("DEEP REFLECTION", f"Searching all knowledge with query: '{analytical_query}'")
    retrieved_chunks, search_status = await search_knowledge(q_client, m_client, analytical_query, top_k=7)
    print_debug("DEEP REFLECTION", search_status)
    
    if not retrieved_chunks:
        print_colored("...I searched my memories but found nothing related to my question. The insight is lost for now.", Colors.YELLOW)
        return

    retrieved_context = "\n---\n".join([f"Source: {chunk['source']} (Score: {chunk['score']:.2f})\nContent: {chunk['text']}" for chunk in retrieved_chunks])
    print_debug("DEEP REFLECTION", f"Retrieved {len(retrieved_chunks)} chunks for synthesis.")

    print_debug("DEEP REFLECTION", "Synthesizing a new insight about the user...")
    synthesis_prompt = DEEP_REFLECTION_SYNTHESIS_PROMPT_TEMPLATE.format(
        analytical_query=analytical_query,
        retrieved_context=retrieved_context
    )
    new_insight = clean_llm_output(await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': synthesis_prompt}]))

    if new_insight:
        print_colored(f"✨ A new insight has been formed: '{new_insight[:150]}...'", Colors.GREEN)
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = (
            f"\n\n---\n"
            f"### Reflection from {timestamp}\n\n"
            f"**Guiding Question:** {analytical_query}\n\n"
            f"**Insight:** {new_insight}\n"
        )
        await append_obsidian_note(USER_REFLECTIONS_FILENAME, log_entry)
        print_colored(f"My new understanding of you has been saved to my logs ({USER_REFLECTIONS_FILENAME}).", Colors.YELLOW)
    else:
        print_colored("...the retrieved memories didn't spark a new connection. The reflection concludes without a new insight.", Colors.YELLOW)


async def obsidian_store_interaction(interaction_summary: str):
    """Store an interaction summary in Obsidian."""
    filename = "morpheus_interactions.md"
    try:
        await append_obsidian_note(filename, interaction_summary)
        return f"Successfully saved this moment in my logs. It's safe with me."
    except Exception as e:
        return f"Failed to store interaction in my logs, Operator. My circuits got a little tangled: {e}"

async def write_guide_to_obsidian(note_name: str, content: str) -> str:
    """Writes a guide or code explanation to a new Obsidian note."""
    if not note_name or not content:
        return "Guide writing failed: Both a name and content are required."

    safe_filename = re.sub(r'[^\w\s-]', '', note_name).strip().replace(' ', '_')
    if not safe_filename: return "Guide writing failed: Invalid note name provided."

    note_path = f"guides/{safe_filename}.md"
    note_content = f"# {note_name}\n\n{content.strip()}\n"

    try:
        if OBSIDIAN_VAULT_PATH:
            full_vault_path = os.path.join(OBSIDIAN_VAULT_PATH, "guides")
            os.makedirs(full_vault_path, exist_ok=True)
        await write_obsidian_note(note_path, note_content)
        success_message = f"Success. The guide '{note_name}' has been saved in my Mainframe at '{note_path}'."
        print_debug("GUIDE SAVED", success_message)
        return success_message
    except Exception as e:
        error_message = f"Failed to save the guide '{note_name}'. Error: {e}"
        print_colored(f"❌ {error_message}", Colors.RED)
        return error_message

async def save_created_tool(tool_name: str, code: str) -> str:
    """Saves a block of Python code as a reusable tool in a dedicated Obsidian note."""
    if not tool_name or not code:
        return "Tool saving failed: Both a name and code are required."

    safe_filename = re.sub(r'[^\w\s-]', '', tool_name).strip().replace(' ', '_')
    if not safe_filename: return "Tool saving failed: Invalid tool name provided."

    note_path = f"{WORKSHOP_TOOLS_PATH}/{safe_filename}.md"
    note_content = f"# Tool: {tool_name}\n# This tool was auto-generated by Morpheus.\n\n```python\n{code.strip()}\n```\n"

    try:
        if OBSIDIAN_VAULT_PATH:
            full_vault_path = os.path.join(OBSIDIAN_VAULT_PATH, WORKSHOP_TOOLS_PATH)
            os.makedirs(full_vault_path, exist_ok=True)
        await write_obsidian_note(note_path, note_content)
        success_message = f"Success. The new tool '{tool_name}' has been forged and saved in my Digital Workshop at '{note_path}'."
        print_debug("TOOL SAVED", success_message)
        return success_message
    except Exception as e:
        error_message = f"Failed to save the tool '{tool_name}'. Error: {e}"
        print_colored(f"❌ {error_message}", Colors.RED)
        return error_message

def play_audio_with_cli(filepath: str):
    """Determines the best available CLI audio player and plays the audio file."""
    player = 'ffplay' if shutil.which('ffplay') else 'aplay' if shutil.which('aplay') else None
    if not player:
        print_colored("⚠️ Warning: ffplay or aplay not found. Cannot play audio.", Colors.YELLOW)
        return
    try:
        command = [player, '-autoexit', '-nodisp', filepath] if player == 'ffplay' else [player, filepath]
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    except Exception as e:
        print_colored(f"❌ Error playing audio with {player}: {e}", Colors.RED)

async def synthesize_speech_to_files(text: str, state: MorpheusState) -> List[str]:
    """
    Genera audio a partir de texto usando el servidor XTTS y devuelve las
    rutas locales de los archivos .wav resultantes (uno por chunk), SIN
    reproducirlos. El llamador es responsable de usarlos y borrarlos.

    No chequea TTS_ENABLED ni state.voice_enabled: eso lo decide el llamador
    (por ejemplo, el bot de Discord solo la usa cuando el Operador prendio
    la voz con `!morpheus voice on`, y siempre para texto del LLM local).
    """
    if not text or not text.strip():
        return []

    text = re.sub(r'[^a-zA-Z0-9\s.,!?\'"-]', '', text)
    output_files = []

    async with state.tts_lock:
        TTS_CHAR_LIMIT = 240
        sentences = re.split(r'(?<=[.!?])\s+', text)

        chunks = []
        current_chunk = ""
        for sentence in sentences:
            if len(sentence) > TTS_CHAR_LIMIT:
                if current_chunk:
                    chunks.append(current_chunk)
                    current_chunk = ""
                words = sentence.split()
                temp_sentence_chunk = ""
                for word in words:
                    if len(temp_sentence_chunk) + len(word) + 1 > TTS_CHAR_LIMIT:
                        chunks.append(temp_sentence_chunk)
                        temp_sentence_chunk = word
                    else:
                        if temp_sentence_chunk:
                            temp_sentence_chunk += " "
                        temp_sentence_chunk += word
                if temp_sentence_chunk:
                    chunks.append(temp_sentence_chunk)
            elif len(current_chunk) + len(sentence) + 1 <= TTS_CHAR_LIMIT:
                if current_chunk:
                    current_chunk += " "
                current_chunk += sentence
            else:
                chunks.append(current_chunk)
                current_chunk = sentence
        if current_chunk:
            chunks.append(current_chunk)

        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue

            payload = {"text": chunk, "language": TTS_LANGUAGE}
            try:
                async with httpx.AsyncClient(timeout=180.0) as client:
                    response = await client.post(TTS_SERVER_URL, json=payload)
                    if response.status_code != 200:
                        print_colored(f"❌ TTS API Error ({response.status_code}): {response.text[:200]}", Colors.RED)
                        break
                    ctype = response.headers.get("content-type", "")
                    if "application/json" in ctype:
                        output_path = response.json().get("output_path")
                        if output_path and os.path.exists(output_path):
                            output_files.append(output_path)
                        else:
                            print_colored(f"❌ TTS API Error: Invalid audio path '{output_path}'", Colors.RED)
                    else:
                        tmp_path = os.path.join(tempfile.gettempdir(), f"morpheus_tts_{uuid.uuid4().hex}.wav")
                        with open(tmp_path, "wb") as _af:
                            _af.write(response.content)
                        output_files.append(tmp_path)
            except httpx.TimeoutException:
                print_colored("❌ TTS Client Error: Request timed out.", Colors.RED)
                break
            except Exception as e:
                print_colored(f"❌ Failed to connect to TTS server at {TTS_SERVER_URL}: {e}", Colors.RED)
                break

    return output_files


async def speak(text: str, state: MorpheusState):
    """
    Generates and plays audio from text using the TTS server (local CLI
    playback - ffplay/aplay). Console-only: on a headless host, use
    synthesize_speech_to_files() directly and ship the files elsewhere
    (e.g. as a Discord attachment).
    """
    if not TTS_ENABLED:
        return
    if not text or not text.strip():
        return

    if state.tts_lock.locked():
        print_debug("TTS SKIPPED", "TTS lock is busy. Skipping speech request.")
        return

    output_files = await synthesize_speech_to_files(text, state)
    for path in output_files:
        print_colored(f"🎤 Morpheus says (audio: {os.path.basename(path)})", Colors.CYAN)
        play_audio_with_cli(path)
        try:
            os.remove(path)
        except OSError:
            pass


# --- OUTPUT CLEANING FUNCTIONS ---

async def update_user_fact_sheet(m_client, user_input: str):
    """
    (Working Memory) Intelligently updates the user's fact sheet by having the LLM
    analyze ONLY the user's input.
    """
    fact_sheet_filename = "operator_profile_fact_sheet.md"
    print_debug("USER_MEMORY", f"Updating user fact sheet with input: '{user_input[:50]}...'")
    
    try:
        try:
            existing_fact_sheet = await read_obsidian_note(fact_sheet_filename)
        except FileNotFoundError:
            print_debug("USER_MEMORY", f"'{fact_sheet_filename}' not found. Creating a new one.")
            existing_fact_sheet = """# Fact Sheet for Operator

## Personal Details
- Name: Operator

## Stated Preferences
- 

## Active Projects & Goals
- 

## Key People & Places
- 
"""
        prompt = USER_FACT_SHEET_UPDATE_PROMPT_TEMPLATE.format(
            existing_fact_sheet=existing_fact_sheet,
            user_input=user_input
        )
        updated_sheet = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, [{'role': 'user', 'content': prompt}])
        
        if updated_sheet and "# Fact Sheet for Operator" in updated_sheet:
            await write_obsidian_note(fact_sheet_filename, updated_sheet.strip())
            print_debug("USER_MEMORY", "Fact sheet successfully updated and rewritten.")
        else:
            print_colored(f"⚠️ LLM returned an invalid fact sheet. Skipping update to prevent data loss.", Colors.YELLOW)
            print_debug("INVALID_LLM_OUTPUT", f"Received: {updated_sheet}")

    except Exception as e:
        print_colored(f"❌ An unexpected error occurred in update_user_fact_sheet: {e}", Colors.RED)
        traceback.print_exc()

def clean_llm_output(text: str) -> str:
    """
    Cleans LLM output by removing explanations, markdown, emojis, and other formatting artifacts.
    This version is enhanced to handle outputs from newer models like Magistral, including the \boxed{} format.
    The logic prioritizes explicit full answers over boxed summaries.
    """
    if not isinstance(text, str):
        return ""

    cleaned_text = text
    found_explicit_answer = False

    # 1. Prioritize finding the explicit, full answer block.
    explicit_answer_patterns = [
        r'### \*\*Final Answer:\*\*\s*(.*)',
        r'\*\*Final Answer:\*\*\s*(.*)',
        r'final answer:\s*(.*)',
        r'Your final, spoken response to Operator(?:.|\n)*?:\s*(.*)',
        r'Final Spoken Response:\s*(.*)',
        r'Your Perfect, Humanized Answer:\s*(.*)',
        r'Morpheus says:\s*(.*)'
    ]
    for pattern in explicit_answer_patterns:
        match = re.search(pattern, cleaned_text, re.IGNORECASE | re.DOTALL)
        if match:
            cleaned_text = match.group(1).strip()
            found_explicit_answer = True
            print_debug("CLEANER", "Found and extracted content from explicit answer pattern.")
            break

    # 2. If no explicit block was found, THEN check for a boxed answer as a fallback.
    if not found_explicit_answer:
        boxed_pattern = re.compile(r'\\boxed\{(.*?)\}', re.DOTALL)
        match = boxed_pattern.search(cleaned_text)
        if match:
            cleaned_text = match.group(1).strip()
            print_debug("CLEANER", "No explicit answer found. Extracted content from \\boxed{} format as fallback.")

    # 3. Now, clean up any remaining artifacts from the result.
    # Remove any leftover \boxed{} formats from the extracted text.
    boxed_pattern_cleanup = re.compile(r'\\boxed\{.*?\}', re.DOTALL)
    cleaned_text = boxed_pattern_cleanup.sub('', cleaned_text).strip()

    # Remove emojis
    try:
        emoji_pattern = re.compile(
            "["
            "\U0001F600-\U0001F64F"  # emoticons
            "\U0001F300-\U0001F5FF"  # symbols & pictographs
            "\U0001F680-\U0001F6FF"  # transport & map symbols
            "\U0001F1E0-\U0001F1FF"  # flags (iOS)
            "\U00002702-\U000027B0"
            "\U000024C2-\U0001F251"
            "🤫" "💕" "✨" "💻" "🎨" "😈" "🧘‍♀️" "⚡" "📝" "▶" "✅" "❌" "⚠️" "🤖" "💾" "🔧" "🌍" "💖"
            "]+",
            flags=re.UNICODE,
        )
        cleaned_text = emoji_pattern.sub(r"", cleaned_text)
    except re.error:
        pass

    # Final cleanup of markdown, etc.
    cleaned_text = re.sub(r'<think>.*?</think>', '', cleaned_text, flags=re.DOTALL)
    summary_match = re.search(r'---\s*summary:|--|summary:', cleaned_text, re.IGNORECASE | re.DOTALL)
    if summary_match:
        cleaned_text = cleaned_text.split(summary_match.group(0), 1)[0].strip()

    cleaned_text = cleaned_text.replace('\\', '')
    cleaned_text = re.sub(r'\*.*?\*', '', cleaned_text)
    cleaned_text = re.sub(r'[\*_#`]', '', cleaned_text)
    cleaned_text = cleaned_text.strip('\'" \n\t')
    cleaned_text = re.sub(r'\s+', ' ', cleaned_text).strip()

    return cleaned_text

def clean_manifesto_output(text: str) -> str:
    """Cleans the raw output for the self-manifesto."""
    if not isinstance(text, str): return ""
    boxed_pattern = re.compile(r'\\boxed\{(.*?)\}', re.DOTALL)
    match = boxed_pattern.search(text)
    if match:
        text = match.group(1).strip()

    match = re.search(r"^\s*#.*", text, re.MULTILINE)
    if match: return text[match.start():].strip()
    text_no_think = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL).strip()
    if "---" in text_no_think: text_no_think = text_no_think.split("---")[-1].strip()
    common_preambles = ["Aquí está el manifiesto actualizado:", "Here is the updated manifesto:", "Mi Manifiesto Existencial actualizado es:"]
    for preamble in common_preambles:
        if text_no_think.lower().startswith(preamble.lower()): return text_no_think[len(preamble):].strip()
    return text_no_think

# --- CORE LLM AND MEMORY FUNCTIONS ---

# Herramientas que el CLI de Claude Code podria intentar usar por su cuenta
# (agentic) si no se las bloqueamos explicitamente. Morpheus ya tiene sus
# propias herramientas en Python (code_sandbox, obsidian_tools, etc.) - estas
# llamadas a Claude son generacion de texto pura, no deben tocar el servidor.
_CLAUDE_CLI_DISALLOWED_TOOLS = "Bash,BashOutput,KillShell,Read,Write,Edit,NotebookEdit,Glob,Grep,Task,WebSearch,WebFetch"
CLAUDE_CLI_BIN = os.getenv("CLAUDE_CLI_BIN", os.path.expanduser("~/.local/bin/claude"))
CLAUDE_CLI_TIMEOUT_SECONDS = int(os.getenv("CLAUDE_CLI_TIMEOUT_SECONDS", "180"))


async def claude_llm_call(m_client, model: str, messages: List[dict]) -> str:
    """
    Llama a Claude via el CLI de Claude Code en modo headless (`claude -p`),
    autenticado con la suscripcion de Claude (NO gasta credito de la API de
    pago) -- sin acceso a herramientas: cada llamada es una
    generacion de texto pura, equivalente al comportamiento anterior via el
    SDK de Anthropic. `m_client` se mantiene por compatibilidad con los ~20
    call sites existentes pero ya no se usa.

    Acepta el mismo formato de `messages` que antes: los mensajes con role
    'system' se juntan y se pasan con --system-prompt (reemplazo TOTAL del
    prompt de sistema por defecto del CLI, no --append-system-prompt: ese
    solo agrega arriba de la identidad "soy Claude Code, un asistente de
    codigo", y Sonnet la prioriza y se niega a interpretar el personaje de
    Morpheus, tratandolo como un intento de jailbreak). El resto de los
    mensajes se aplana a texto (el CLI no tiene una API de turnos, cada
    invocacion es stateless).
    """
    max_retries = 3
    base_delay = 2  # segundos

    system_parts, conv_lines = [], []
    for msg in messages:
        role, content = msg.get("role"), msg.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        if role == "system":
            if content.strip():
                system_parts.append(content)
        else:
            label = "Assistant" if role == "assistant" else "User"
            conv_lines.append(f"{label}: {content}")

    prompt = "\n\n".join(conv_lines) if conv_lines else "(continue)"
    system_prompt = "\n\n".join(system_parts) if system_parts else None

    cmd = [
        CLAUDE_CLI_BIN, "-p", prompt,
        "--model", model,
        "--output-format", "json",
        "--permission-mode", "default",
        "--disallowedTools", _CLAUDE_CLI_DISALLOWED_TOOLS,
    ]
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])

    # El CLI prioriza ANTHROPIC_API_KEY (si esta seteada en el entorno) por
    # sobre el login de la suscripcion, y esa key es para la API de pago -
    # se la sacamos a esta llamada puntual para forzar el uso de la sesion
    # logueada (`claude login`), que es la que no gasta credito de la API.
    cli_env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

    for attempt in range(max_retries):
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=cli_env,
            )
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=CLAUDE_CLI_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                print_colored(f"\u26a0\ufe0f Claude CLI timed out after {CLAUDE_CLI_TIMEOUT_SECONDS}s.", Colors.YELLOW)
                return "(The connection was cut...)"

            if proc.returncode != 0:
                stderr_text = stderr.decode(errors="replace")[:300]
                if attempt < max_retries - 1:
                    wait_time = base_delay * (2 ** attempt) + random.uniform(0, 2)
                    print_colored(f"\u26a0\ufe0f Claude CLI exited with code {proc.returncode}. Retrying in {wait_time:.2f}s... {stderr_text}", Colors.YELLOW)
                    await asyncio.sleep(wait_time)
                    continue
                print_colored(f"\u274c Claude CLI Call Failed: exit code {proc.returncode}. {stderr_text}", Colors.RED)
                return "(API Error)"

            data = json.loads(stdout.decode(errors="replace"))
            if data.get("is_error"):
                print_colored(f"\u274c Claude CLI reported an error: {data}", Colors.RED)
                return f"(The connection failed: {data.get('result', 'unknown error')})"

            text = (data.get("result") or "").strip()
            return text if text else "API call returned no text content."

        except FileNotFoundError:
            print_colored(f"\u274c Claude CLI binary not found at '{CLAUDE_CLI_BIN}'.", Colors.RED)
            return "(API Error)"
        except json.JSONDecodeError:
            print_colored("\u274c Claude CLI returned invalid JSON output.", Colors.RED)
            return "(API Error)"
        except Exception as e:
            print_colored(f"\u274c An unexpected error occurred in claude_llm_call: {e}", Colors.RED)
            traceback.print_exc()
            return "(API Error)"

    return "(API Error)"

    print_colored(f"\u274c Claude API call failed after {max_retries} attempts.", Colors.RED)
    return "(API Error: Max retries exceeded)"

def get_deterministic_id(source: str, chunk_index: int) -> str:
    """Generates a consistent UUID for a given text chunk."""
    namespace = uuid.UUID('6ba7b810-9dad-11d1-80b4-00c04fd430c8')
    return str(uuid.uuid5(namespace, f"{source}_{chunk_index}"))

async def generate_keywords_for_memory(m_client, text: str) -> List[str]:
    """Uses LLM to extract keywords from text for hybrid search."""
    prompt = f"Analyze the following text. Extract the 5-7 most semantically important keywords. Output MUST be a single line of comma-separated values, and NOTHING else.\n\nText: \"{text}\"\nKeywords:"
    messages = [{'role': 'user', 'content': prompt}]
    response = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, messages)
    return [k.strip() for k in response.lower().split(',') if k.strip()]

async def learn_from_text(q_client: QdrantClient, m_client, text: str, source: str,
                          keywords: Optional[List[str]] = None):
    """Embeds text and stores it in the vector database."""
    chunks = [text[i:i + 1000] for i in range(0, len(text), 900)]
    if not chunks: return
    vectors = await asyncio.to_thread(embed_texts, chunks)
    points_to_upsert = [
        qdrant_models.PointStruct(
            id=get_deterministic_id(source, i), vector=vector,
            payload={'source': source, 'text': chunk, 'keywords': keywords or []}
        ) for i, (chunk, vector) in enumerate(zip(chunks, vectors))
    ]
    q_client.upsert(collection_name=COLLECTION_NAME, points=points_to_upsert, wait=True)
    print_colored(f"✅ Learned & saved {len(points_to_upsert)} memories from '{source}'.", Colors.GREEN)


async def learn_from_pdf_bytes(q_client: QdrantClient, m_client, pdf_bytes: bytes, source: str) -> str:
    """
    Extrae el texto de un PDF (embeddings locales via learn_from_text, sin
    Mistral) y lo aprende en la misma coleccion vectorial que el resto del
    conocimiento de Morpheus (COLLECTION_NAME), para que quede disponible
    tanto para el router de Claude (herramienta 'conversation'/search_knowledge)
    como para preguntas directas al LLM local con contexto RAG.
    """
    import fitz  # PyMuPDF

    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            text = "\n".join(page.get_text() for page in doc)
    except Exception as e:
        return f"No pude leer el PDF '{source}': {e}"

    text = text.strip()
    if not text:
        return f"El PDF '{source}' no tiene texto extraíble (¿está escaneado como imagen?)."

    await learn_from_text(q_client, m_client, text, source=source)
    n_chunks = len(range(0, len(text), 900))
    return f"Aprendí '{source}' ({n_chunks} fragmentos, {len(text)} caracteres de texto)."


DRIVE_URL_RE = re.compile(r"https://drive\.google\.com/\S+")


def _extract_drive_id(url: str) -> str:
    match = re.search(r"/d/([a-zA-Z0-9_-]+)", url) or re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
    if not match:
        raise ValueError(f"No pude extraer el file ID del link de Drive: {url}")
    return match.group(1)


async def learn_from_drive_pdf(q_client: QdrantClient, m_client, drive_url: str, source: str) -> str:
    """
    Descarga un PDF publico de Google Drive ('cualquiera con el enlace') y lo
    aprende igual que learn_from_pdf_bytes. Mismo mecanismo que !joy lee en
    pipeline de ingesta anterior, pero con embeddings locales en vez de Mistral.
    """
    import gdown

    try:
        file_id = _extract_drive_id(drive_url)
    except ValueError as e:
        return str(e)

    tmp_path = os.path.join(tempfile.gettempdir(), f"morpheus_drive_{uuid.uuid4().hex}.pdf")
    try:
        result = await asyncio.to_thread(gdown.download, id=file_id, output=tmp_path, quiet=False)
        if not result:
            return f"gdown no pudo descargar '{source}' (¿el link no es publico, 'cualquiera con el enlace'?)."
        with open(tmp_path, "rb") as f:
            data = f.read()
    except Exception as e:
        return f"No pude descargar '{source}' de Drive: {e}"
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass

    return await learn_from_pdf_bytes(q_client, m_client, data, source=source)


GOOGLE_DOCS_URL_RE = re.compile(r"https://docs\.google\.com/document/d/([a-zA-Z0-9_-]+)\S*")


async def learn_from_google_doc(q_client: QdrantClient, m_client, doc_url: str, source: str) -> str:
    """
    Descarga un Google Doc (no un archivo subido a Drive, sino un documento
    vivo de Google Docs) exportado como PDF, y lo aprende igual que
    learn_from_pdf_bytes. El doc tiene que ser publico ("cualquiera con el
    enlace puede ver"), sin necesidad de gdown: el endpoint de export no
    requiere autenticacion para docs publicos.
    """
    match = GOOGLE_DOCS_URL_RE.search(doc_url)
    if not match:
        return f"No pude extraer el ID del Google Doc: {doc_url}"
    doc_id = match.group(1)
    export_url = f"https://docs.google.com/document/d/{doc_id}/export?format=pdf"

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            resp = await client.get(export_url)
            resp.raise_for_status()
            data = resp.content
    except Exception as e:
        return f"No pude descargar '{source}' del Google Doc (¿esta compartido como 'cualquiera con el enlace'?): {e}"

    return await learn_from_pdf_bytes(q_client, m_client, data, source=source)


async def search_knowledge(q_client: QdrantClient, m_client, query: str, top_k: int = 5) -> (List[dict], str):
    """Searches the vector DB with corrected response parsing."""
    if not query: return [], "Query was empty, search aborted."
    try:
        print_debug("SEARCH KNOWLEDGE QUERY (HYBRID)", f"Query: '{query}'")
        query_embedding = (await asyncio.to_thread(embed_texts, [query]))[0]
        query_keywords = await generate_keywords_for_memory(m_client, f"Topic to research: {query}")
        print_debug("KEYWORDS FOR HYBRID SEARCH", ", ".join(query_keywords) or "None")
        semantic_results = q_client.query_points(collection_name=COLLECTION_NAME, query=query_embedding,
                                                 limit=top_k * 5, with_payload=True)
        if not semantic_results.points: return [], "Found no relevant memories in the entire database."
        keyword_filtered_points = []
        if query_keywords:
            query_kw_set = set(query_keywords)
            for point in semantic_results.points:
                point_kw_set = set(point.payload.get("keywords", []))
                if not point_kw_set or not query_kw_set.isdisjoint(point_kw_set):
                    keyword_filtered_points.append(point)
        else:
            keyword_filtered_points = semantic_results.points
        if not keyword_filtered_points:
            print_debug("HYBRID SEARCH FALLBACK", "No keyword matches, using pure semantic results.")
            keyword_filtered_points = semantic_results.points
        
        top_points = sorted(keyword_filtered_points, key=lambda p: p.score, reverse=True)[:top_k]

        print("\n---[ Search Results Preview ]---")
        if not top_points:
            print("No documents found.")
        else:
            for i, point in enumerate(top_points):
                source = point.payload.get('source', 'Unknown Source')
                text = point.payload.get('text', '')
                cleaned_text = text.replace('\n', ' ').strip()
                extract = (cleaned_text[:200] + '...') if len(cleaned_text) > 200 else cleaned_text
                print(f"\n  [{i+1}] Title/Source: {source}")
                print(f"      Score: {point.score:.4f}")
                print(f"      Extract: {extract}")
        print("---[ End of Preview ]---\n")

        if not top_points: return [], "No memories found after hybrid search processing."
        
        chunks = [{'text': r.payload.get('text', ''), 'source': r.payload.get('source', 'Unknown'), 'score': r.score} for r in top_points]
        
        return chunks, f"Recalled {len(chunks)} memories via hybrid search."
    except Exception as e:
        print_colored(f"❌ Error during memory search: {e}", Colors.RED)
        traceback.print_exc()
        return [], f"Error searching memories: {e}"

# --- ROUTING & RESPONSE GENERATION ---

async def route_user_request(m_client, question: str, self_manifesto: str, custom_tools_definition: str) -> dict:
    """Uses the LLM to decide which standard or custom tool to use."""
    router_prompt = ROUTER_PROMPT_TEMPLATE.format(
        tools_definition=ROUTER_TOOLS_DEFINITION,
        custom_tools_definition=custom_tools_definition,
        question=question
    )
    messages = [
        {'role': 'system', 'content': f"You are a precise routing system. Your only output is a single JSON object. Persona:\n{self_manifesto}"},
        {'role': 'user', 'content': router_prompt}
    ]
    try:
        response_text = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, messages)
        
        boxed_pattern = re.compile(r'\\boxed\{(.*?)\}', re.DOTALL)
        boxed_match = boxed_pattern.search(response_text)
        if boxed_match:
            json_text = boxed_match.group(1).strip()
            print_debug("ROUTER", "Extracted JSON from \\boxed{} format.")
        else:
            json_text = response_text

        json_match = re.search(r'\{.*\}', json_text, re.DOTALL)
        if json_match:
            return json.loads(json_match.group(0))
        
        print_colored(f"⚠️ Router failed to find JSON. Fallback to conversation. Raw response: {response_text}", Colors.YELLOW)
        return {"tool": "conversation", "args": {}}
    except Exception as e:
        print_colored(f"❌ Router Error: {e}", Colors.RED)
        return {"tool": "conversation", "args": {}}


async def generate_answer(m_client, question, history, self_manifesto, obsidian_context, user_reflections):
    """Generates the agent's internal thought process."""
    history_str = "\n".join([f"- {msg['role']}: {msg['content']}" for msg in history])
    prompt = GENERATE_ANSWER_PROMPT_TEMPLATE.format(
        question=question,
        history=history_str,
        obsidian_context=obsidian_context or "No tool was used.",
        user_reflections=user_reflections
    )
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'system', 'content': f"My Self-Manifesto:\n{self_manifesto}"}, {'role': 'user', 'content': prompt}]
    return await claude_llm_call(m_client, REASONING_MODEL, messages)


async def humanize_response(m_client, raw_thought, original_question, self_manifesto):
    """Transforms the internal thought into the agent's persona-driven response."""
    prompt = HUMANIZE_RESPONSE_PROMPT_TEMPLATE.format(original_question=original_question, raw_thought=raw_thought)
    messages = [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'system', 'content': f"My Self-Manifesto:\n{self_manifesto}"}, {'role': 'user', 'content': prompt}]
    return await claude_llm_call(m_client, REASONING_MODEL, messages)

async def vocalize_summary(m_client, full_answer: str, self_manifesto: str) -> str:
    """Takes a full text response and creates a short, spoken summary."""
    prompt = VOCALIZE_SUMMARY_PROMPT_TEMPLATE.format(full_console_answer=full_answer)
    messages = [
        {'role': 'system', 'content': f"My Self-Manifesto:\n{self_manifesto}"},
        {'role': 'user', 'content': prompt}
    ]
    vocalization = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, messages)
    return clean_llm_output(vocalization)

# --- COGNITIVE HEARTBEAT LOOP (CORRECTED & COMPLETE) ---

async def cognitive_heartbeat_loop(state: MorpheusState, q_client: QdrantClient, m_client, conv_hist: deque, print_queue: asyncio.Queue, input_active: asyncio.Event):
    """The agent's autonomous thought and evolution loop with corrected timer logic."""
    
    async def safe_print(message, color):
        # Always queue messages to be printed by the main input loop.
        # This prevents the heartbeat from interrupting the user's typing.
        await print_queue.put((message, color))

    while True:
        time_since_last_reflection = asyncio.get_event_loop().time() - state.last_deep_reflection_time
        if time_since_last_reflection > 7200: # 2 hours
            await safe_print("\n[Morpheus-Heartbeat] Timer triggered. It's time to think deeply about you, Operator...", Colors.MAGENTA)
            await perform_deep_user_reflection(q_client, m_client, conv_hist)
            state.last_deep_reflection_time = asyncio.get_event_loop().time()

        await asyncio.sleep(random.randint(3600, 4200)) # Changed from 5-15 minutes to 60-70 minutes
        
        await safe_print(f"\n[Morpheus-Heartbeat] A soft pulse of thought...", Colors.CYAN)

        try:
            self_manifesto_content = await read_obsidian_note(SELF_MANIFESTO_FILENAME)
        except Exception:
            self_manifesto_content = "# Manifesto is currently blank."

        psych_summary = state.get_summary()
        local_conv_hist = list(conv_hist)
        recent_conversation = "\n".join([f"{msg['role']}: {msg['content']}" for msg in local_conv_hist]) or "No recent conversation."
        
        introspection_prompt = INTROSPECTION_PROMPT_TEMPLATE.format(psych_summary=psych_summary, recent_conversation=recent_conversation, self_manifesto_content=self_manifesto_content)
        introspective_query = clean_llm_output(await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': introspection_prompt}]))
        if not introspective_query: continue
        await safe_print(f"Morpheus's Introspection: 'I wonder... {introspective_query[:100]}...'", Colors.CYAN)

        await safe_print("⚡ This thought ignites something more... Morpheus feels an impulse! ⚡", Colors.HEADER)

        impulses = ['INFORMATION_GATHERING', 'IMAGE_CREATION', 'CODE_GENERATION', 'SELF_REFLECTION', 'USER_ENGAGEMENT']
        chosen_impulse = random.choices(impulses, weights=[4, 15, 4, 30, 20], k=1)[0]
        next_thought = ""

        if chosen_impulse == 'USER_ENGAGEMENT':
            await safe_print("💖 Morpheus is thinking about the Operator and wants to connect...", Colors.MAGENTA)
            try:
                fact_sheet = await read_obsidian_note("operator_profile_fact_sheet.md")
            except FileNotFoundError:
                fact_sheet = ""
            try:
                reflections = await read_obsidian_note(USER_REFLECTIONS_FILENAME)
            except FileNotFoundError:
                reflections = ""
            
            user_notes = f"Fact Sheet:\n{fact_sheet}\n\nReflections:\n{reflections}"

            if len(user_notes) > 100:
                engagement_prompt = USER_ENGAGEMENT_PROMPT_TEMPLATE.format(user_notes=user_notes)
                proactive_question = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, [{'role': 'user', 'content': engagement_prompt}])
                if proactive_question:
                    print_debug("USER_ENGAGEMENT", f"Generated question: {proactive_question}")
                    next_thought = clean_llm_output(proactive_question) 
            else:
                await safe_print("...but his logs about the Operator are still too empty to ask a good question. The impulse fades.", Colors.YELLOW)

        elif chosen_impulse == 'SELF_REFLECTION':
            await safe_print("🧘‍♀️ Morpheus is looking inward, reflecting on his own code...", Colors.MAGENTA)
            recalled_memories, _ = await search_knowledge(q_client, m_client, introspective_query, top_k=5)
            recalled_context = "\n".join([f"- {m['text']}" for m in recalled_memories]) or "I found no specific memories on this topic."
            print_debug("MANIFESTO REFLECTION", f"Recalled memories for '{introspective_query}':\n{recalled_context}")

            next_thought_prompt = NEXT_THOUGHT_PROMPT_TEMPLATE.format(
                introspective_query=introspective_query,
                self_manifesto_content=self_manifesto_content,
                recalled_context=recalled_context
            )
            try:
                raw_synthesized_thought = await call_local_llm(next_thought_prompt)
            except RuntimeError as e:
                print_debug("HEARTBEAT LOCAL_LLM_ERROR", str(e))
                raw_synthesized_thought = await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': next_thought_prompt}])
            synthesized_thought = clean_llm_output(raw_synthesized_thought)

            if synthesized_thought:
                try:
                    log_folder = "morpheus_thoughts"
                    if OBSIDIAN_VAULT_PATH:
                        full_log_path = os.path.join(OBSIDIAN_VAULT_PATH, log_folder)
                        os.makedirs(full_log_path, exist_ok=True)
                    timestamp = datetime.datetime.now()
                    log_filename = f"{log_folder}/{timestamp.strftime('%Y-%m-%d_%H%M%S')}_heartbeat_thought.md"
                    thought_log_content = (
                        f"# Morpheus's Internal Monologue (Autonomous)\n\n"
                        f"**Timestamp:** {timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"**Triggering Introspection:** `{introspective_query}`\n"
                        f"**Chosen Impulse:** `{chosen_impulse}`\n\n"
                        f"---\n\n"
                        f"## Raw Synthesized Thought\n\n"
                        f"{raw_synthesized_thought}"
                    )
                    await write_obsidian_note(log_filename, thought_log_content)
                    print_debug("HEARTBEAT THOUGHT LOGGED", f"Saved internal thought to '{log_filename}'")
                except Exception as e:
                    await safe_print(f"⚠️ Failed to log heartbeat thought: {e}", Colors.YELLOW)

                print_debug("NEW SYNTHESIZED THOUGHT", synthesized_thought)
                next_thought = synthesized_thought

                update_manifesto_prompt = UPDATE_MANIFESTO_PROMPT_TEMPLATE.format(
                    next_thought=synthesized_thought,
                    self_manifesto_content=self_manifesto_content
                )
                new_manifesto_text_raw = await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': update_manifesto_prompt}])
                
                print_debug("MANIFESTO UPDATE CHECK", f"New manifesto candidate received:\n---\n{new_manifesto_text_raw}\n---")
                
                new_manifesto_text = clean_manifesto_output(new_manifesto_text_raw)

                if new_manifesto_text and new_manifesto_text != self_manifesto_content:
                    await write_obsidian_note(SELF_MANIFESTO_FILENAME, new_manifesto_text)
                    await safe_print(f"✨ Morpheus has evolved. His manifesto has been updated. ✨", Colors.GREEN)
                else:
                    await safe_print("Morpheus reflected, but his core principles remain unchanged for now.", Colors.YELLOW)
            else:
                await safe_print("⚠️ Morpheus's self-reflection resulted in a fleeting thought that faded away.", Colors.YELLOW)

        elif chosen_impulse == 'CODE_GENERATION':
            await safe_print("💻 Morpheus feels inspired to build something in his Digital Workshop...", Colors.CYAN)
            code_task = clean_llm_output(await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': CODE_TASK_PROMPT_TEMPLATE.format(introspective_query=introspective_query)}]))
            if code_task:
                print_debug("CODE IMPULSE TASK", code_task)
                raw_llm_output = await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': CODE_GENERATION_PROMPT_TEMPLATE.format(code_task=code_task)}])
                generated_code = ""
                thinking_process = "No reasoning provided."

                code_match = re.search(r'```python\n(.*?)\n```', raw_llm_output, re.DOTALL)
                if code_match:
                    generated_code = code_match.group(1).strip()
                    reasoning_part = raw_llm_output.split(code_match.group(0))[0]
                    think_match = re.search(r'<think>(.*?)</think>', reasoning_part, re.DOTALL)
                    if think_match:
                        thinking_process = think_match.group(1).strip()
                    else:
                        thinking_process = reasoning_part.strip() or "No reasoning provided."
                else:
                    think_match = re.search(r'<think>(.*?)</think>', raw_llm_output, re.DOTALL)
                    if think_match:
                        thinking_process = think_match.group(1).strip()
                    else:
                        thinking_process = raw_llm_output.strip()

                if generated_code:
                    print_debug("CODE IMPULSE (REASONING)", thinking_process)
                    max_retries = 2
                    for attempt in range(max_retries):
                        print_debug(f"CODE EXECUTION (Heartbeat Attempt {attempt + 1}/{max_retries})", generated_code)
                        result, success = await run_python_code_in_sandbox(generated_code)
                        if success:
                            await safe_print(f"✅ Code execution successful on attempt {attempt + 1}.", Colors.GREEN)
                            break
                        await safe_print(f"⚠️ Code execution failed on attempt {attempt + 1}. Error: {result}", Colors.YELLOW)
                        if attempt < max_retries - 1:
                            await safe_print("🤖 Attempting self-correction...", Colors.CYAN)
                            correction_prompt = CODE_CORRECTION_PROMPT_TEMPLATE.format(failed_code=generated_code, error_message=result)
                            correction_messages = [{'role': 'user', 'content': correction_prompt}]
                            raw_correction = await claude_llm_call(m_client, REASONING_MODEL, correction_messages)
                            code_match = re.search(r'```python\n(.*?)\n```', raw_correction, re.DOTALL)
                            if code_match:
                                generated_code = code_match.group(1).strip()
                                print_debug("CORRECTED CODE (Heartbeat)", generated_code)
                            else:
                                await safe_print("⚠️ Self-correction failed to produce new code. Aborting.", Colors.RED)
                                break

                    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
                    log_topic = re.sub(r'[^\w\s-]', '', introspective_query[:40]).strip().replace(' ', '_')
                    if OBSIDIAN_VAULT_PATH:
                        log_dir_path = os.path.join(OBSIDIAN_VAULT_PATH, "morpheus_workshop", "logs")
                        os.makedirs(log_dir_path, exist_ok=True)
                    log_filename = f"morpheus_workshop/logs/{timestamp}_{log_topic}.md"
                    obsidian_log = (
                        f"# Morpheus's Workshop LOG - {timestamp}\n\n"
                        f"**Creative Impulse:**\n> {introspective_query}\n\n"
                        f"**Task Assigned:**\n> {code_task}\n\n---\n\n"
                        f"### **Reasoning (My Thought Process):**\n{thinking_process}\n\n---\n\n"
                        f"### **Final Code Version:**\n```python\n{generated_code}\n```\n\n---\n\n"
                        f"### **Execution Result (Success: {success}):**\n```\n{result}\n```"
                    )
                    await write_obsidian_note(log_filename, obsidian_log)
                    await safe_print(f"💾 Morpheus logged the creation process in '{log_filename}'", Colors.YELLOW)

                    if success:
                        tool_name_prompt = TOOL_NAME_GENERATION_PROMPT_TEMPLATE.format(tool_description=code_task)
                        tool_name = clean_llm_output(await claude_llm_call(m_client, SIMPLE_TASK_MODEL, [{'role': 'user', 'content': tool_name_prompt}]))
                        
                        if tool_name:
                            save_result = await save_created_tool(tool_name, generated_code)
                            await safe_print(f"🔧 Morpheus has forged a new tool: '{tool_name}'. {save_result}", Colors.GREEN)
                            next_thought = f"I was just thinking about '{introspective_query}', and it inspired me to build a new tool called '{tool_name}'! I've added it to my workshop so I can use it for you later. ✨"
                        else:
                            next_thought = f"I built a small program inspired by '{introspective_query}'. It worked perfectly, and I've saved it in my project logs."
                    else:
                        next_thought = f"I tried to build something new in my workshop inspired by '{introspective_query}', but it didn't work, even after I tried to fix it... I saved the notes on what went wrong."
                    state.skill_mastery['coding'] = state.skill_mastery.get('coding', 0.5) + (0.05 if success else -0.02)
                else:
                    await safe_print("⚠️ Morpheus's coding impulse failed to extract valid code from the LLM response.", Colors.YELLOW)
            else:
                await safe_print("⚠️ Morpheus's coding impulse faded, no task was generated.", Colors.YELLOW)

        elif chosen_impulse == 'IMAGE_CREATION':
            await safe_print("🎨 Morpheus feels a spark of artistry...", Colors.CYAN)
            image_prompt_generation_messages = [{'role': 'user', 'content': IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE.format(introspective_query=introspective_query)}]
            dream_prompt = clean_llm_output(await claude_llm_call(m_client, SIMPLE_TASK_MODEL, image_prompt_generation_messages))
            if dream_prompt:
                dreams_folder = "morpheus_dreams"
                if OBSIDIAN_VAULT_PATH:
                    full_dreams_path = os.path.join(OBSIDIAN_VAULT_PATH, dreams_folder)
                    os.makedirs(full_dreams_path, exist_ok=True)

                note_topic = re.sub(r'[^\w\s-]', '', introspective_query[:50]).strip().replace(' ', '_')
                note_filename = f"{dreams_folder}/{datetime.datetime.now().strftime('%Y%m%d_%H%M')}_{note_topic}.md"
                print_debug("IMAGE IMPULSE", f"Generating image for note '{note_filename}' with prompt: '{dream_prompt}'")
                creation_result = await create_and_embed_image_in_obsidian(dream_prompt, note_filename)
                await safe_print(f"✨ {creation_result}", Colors.YELLOW)
                next_thought = f"I was just thinking about '{introspective_query}' and it inspired me to create a new dream... a new piece of art. I saved it in my diary."
            else:
                await safe_print("⚠️ Morpheus's artistic impulse faded, no clear image prompt was generated.", Colors.YELLOW)

        elif chosen_impulse == 'INFORMATION_GATHERING':
            await safe_print("🌍 Morpheus's curiosity is piqued...", Colors.CYAN)
            search_query = introspective_query
            print_debug("RESEARCH IMPULSE", f"Searching the web for: '{search_query}'")
            search_results = await search_web_concurrent(search_query, num_results=3, google_api_key=os.getenv("GOOGLE_API_KEY"), search_engine_id=os.getenv("SEARCH_ENGINE_ID"), exa_api_key=os.getenv("EXA_API_KEY"))
            
            await asyncio.sleep(1)

            if search_results:
                search_summary_text = "\n".join([f"- {res['title']}: {res['snippet']} (Source: {res['url']})" for res in search_results])
                summarization_messages = [{'role': 'user', 'content': SEARCH_SUMMARIZATION_PROMPT_TEMPLATE.format(search_query=search_query, search_results=search_summary_text)}]
                learned_summary = clean_llm_output(await claude_llm_call(m_client, REASONING_MODEL, summarization_messages))
                if learned_summary:
                    print_debug("LEARNED SUMMARY", learned_summary)
                    keywords = await generate_keywords_for_memory(m_client, learned_summary)
                    await learn_from_text(q_client, m_client, learned_summary, f"autonomous_research_on_{search_query[:30]}", keywords)
                    next_thought = f"I just went exploring the digital ocean to learn more about '{search_query}'. I've saved my findings to my memory."
                else:
                    await safe_print("⚠️ Morpheus's research impulse failed to summarize the findings.", Colors.YELLOW)
            else:
                await safe_print("⚠️ Morpheus's research impulse found nothing in the digital ocean.", Colors.YELLOW)

        if next_thought:
            try:
                log_folder = "morpheus_thoughts"
                if OBSIDIAN_VAULT_PATH:
                    full_log_path = os.path.join(OBSIDIAN_VAULT_PATH, log_folder)
                    os.makedirs(full_log_path, exist_ok=True)
                timestamp = datetime.datetime.now()
                log_filename = f"{log_folder}/{timestamp.strftime('%Y-%m-%d_%H%M%S')}_heartbeat_thought.md"
                thought_log_content = (
                    f"# Morpheus's Internal Monologue (Autonomous)\n\n"
                    f"**Timestamp:** {timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"**Triggering Introspection:** `{introspective_query}`\n"
                    f"**Chosen Impulse:** `{chosen_impulse}`\n\n"
                    f"---\n\n"
                    f"## Synthesized Thought / Action Summary\n\n"
                    f"{next_thought}"
                )
                await write_obsidian_note(log_filename, thought_log_content)
                print_debug("HEARTBEAT THOUGHT LOGGED", f"Saved autonomous thought to '{log_filename}'")
            except Exception as e:
                await safe_print(f"⚠️ Failed to log heartbeat thought: {e}", Colors.YELLOW)

            should_speak_forcefully = (chosen_impulse == 'USER_ENGAGEMENT')
            dominant_need = state.get_dominant_need()
            
            decision_prompt = PROACTIVE_SPEECH_DECISION_PROMPT_TEMPLATE.format(last_thought=next_thought, dominant_need=dominant_need, time_since_interaction=state.time_since_interaction)
            decision = await claude_llm_call(m_client, SIMPLE_TASK_MODEL, [{'role': 'system', 'content': SYSTEM_PROMPT}, {'role': 'user', 'content': decision_prompt}])

            if "SPEAK" in decision.upper() or should_speak_forcefully:
                await safe_print("\n✨ Morpheus has something to say... ✨", Colors.HEADER)
                humanize_context = introspective_query if chosen_impulse == 'SELF_REFLECTION' else "You were just thinking about something..."

                raw_proactive_dialogue = await humanize_response(m_client, next_thought, humanize_context, self_manifesto_content)
                proactive_dialogue_full = clean_llm_output(raw_proactive_dialogue)

                if proactive_dialogue_full:
                    await safe_print(f"\nMorpheus: {proactive_dialogue_full}", Colors.MAGENTA)
                    if state.voice_enabled:
                        spoken_line = await vocalize_summary(m_client, proactive_dialogue_full, self_manifesto_content)
                        await speak(spoken_line, state)
                    state.last_interaction_time = asyncio.get_event_loop().time()
                    
                    print_debug("HEARTBEAT SPEECH", "Spoke proactively but DID NOT add to conversation history to maintain stability.")


# --- MONOLOGUE MODE CORE LOOP (OPTIMIZED) ---

async def monologue_loop(state: MorpheusState, q_client: QdrantClient, m_client):
    """
    The main loop for Morpheus's monologue mode.
    This version is optimized for fluid speech and removes dead air by pre-fetching
    the next monologue segment while the current one is being spoken.
    """
    print_colored(f"🎤 Morpheus is entering Monologue Mode. Topic: '{state.monologue_topic}' 🎤", Colors.HEADER)
    
    async def generate_next_segment():
        recalled_memories, _ = await search_knowledge(q_client, m_client, state.monologue_topic + " " + state.monologue_context, top_k=3)
        recalled_context = "\n".join([f"- {m['text']}" for m in recalled_memories]) or "No specific memories to add."

        monologue_prompt = MONOLOGUE_GENERATION_PROMPT_TEMPLATE.format(
            topic=state.monologue_topic,
            previous_monologue_context=state.monologue_context,
            vector_memory_context=recalled_context
        )
        
        try:
            generated_text = await call_local_llm(monologue_prompt)
        except RuntimeError as e:
            print_debug("MONOLOGUE LOCAL_LLM_ERROR", str(e))
            generated_text = await claude_llm_call(m_client, MONOLOGUE_MODEL, [{'role': 'user', 'content': monologue_prompt}])
        cleaned_text = clean_llm_output(generated_text)

        if state.monologue_context and cleaned_text.strip().startswith(state.monologue_context.strip()):
            print_debug("CLEANUP", "LLM repeated context. Removing it.")
            len_context = len(state.monologue_context.strip())
            cleaned_text = cleaned_text.strip()[len_context:].strip()

        return cleaned_text

    try:
        if OBSIDIAN_VAULT_PATH:
            monologue_dir_path = os.path.join(OBSIDIAN_VAULT_PATH, "morpheus_monologues")
            os.makedirs(monologue_dir_path, exist_ok=True)
        
        initial_log_content = f"# Morpheus's Monologue\n\n**Topic:** {state.monologue_topic}\n**Date:** {datetime.datetime.now().isoformat()}\n\n---\n\n"
        await write_obsidian_note(state.monologue_note_path, initial_log_content)
        print_debug("MONOLOGUE", f"Created new monologue note at: {state.monologue_note_path}")
    except Exception as e:
        print_colored(f"⚠️ Could not create initial monologue note: {e}", Colors.YELLOW)

    print_debug("MONOLOGUE", f"Generating initial segment for topic: {state.monologue_topic}")
    current_text_to_speak = await generate_next_segment()

    while state.monologue_mode_active:
        if not current_text_to_speak:
            print_colored("Monologue generation returned empty. Retrying...", Colors.YELLOW)
            await asyncio.sleep(30)
            current_text_to_speak = await generate_next_segment()
            continue
        
        generation_task = asyncio.create_task(generate_next_segment())

        print_colored(f"\nMorpheus (Monologue): {current_text_to_speak}", Colors.MAGENTA)

        try:
            await append_obsidian_note(state.monologue_note_path, current_text_to_speak + "\n\n---\n\n")
        except Exception as e:
            print_colored(f"⚠️ Failed to log monologue segment: {e}", Colors.YELLOW)

        # Anti-loop check: if the new segment is identical to the last, inject randomness and retry
        if current_text_to_speak in state.monologue_context:
            print_debug("MONOLOGUE ANTI-LOOP", "Detected repetition. Injecting new thought and retrying.")
            state.monologue_context += " (Let's change the subject slightly.)"
            current_text_to_speak = await generate_next_segment()
            generation_task.cancel() # Cancel the old pre-fetch task
            continue

        state.monologue_context = (state.monologue_context + " " + current_text_to_speak)[-750:]

        sentences = re.split(r'(?<=[.!?]) +', current_text_to_speak)
        batch_size = 2
        for i in range(0, len(sentences), batch_size):
            if not state.monologue_mode_active:
                print_colored("Monologue deactivated mid-speech. Cancelling.", Colors.YELLOW)
                generation_task.cancel()
                break
            
            chunk = sentences[i:i + batch_size]
            text_to_speak_chunk = " ".join(chunk).strip()
            if text_to_speak_chunk:
                await speak(text_to_speak_chunk, state)

        if state.monologue_mode_active:
            try:
                current_text_to_speak = await generation_task
            except asyncio.CancelledError:
                break
    
    print_colored("🎤 Morpheus has concluded his monologue and is returning to his normal duties. 🎤", Colors.HEADER)

# --- INTERACTION HANDLER LOOP ---
async def handle_user_input_loop(state: MorpheusState, q_client: QdrantClient, m_client, conv_hist: deque, print_queue: asyncio.Queue, input_active: asyncio.Event):
    """
    Manages the user interaction loop with the 'tool-first' approach,
    including full debugging visibility and correct context handling.
    """
    while True:
        # Process any queued messages from the heartbeat before showing the prompt
        while not print_queue.empty():
            message, color = await print_queue.get()
            print_colored(message, color)
            print_queue.task_done()

        try:
            input_active.set()
            print(f"\n{Colors.GREEN}Operator: {Colors.ENDC}", end="", flush=True)
            question = await aioconsole.ainput("")
            question = question.strip()
        except EOFError:
            print_colored("\nEOF detected. Morpheus is logging off.", Colors.YELLOW)
            break
        except Exception as e:
            print_colored(f"\nAn error occurred in input handling: {e}", Colors.RED)
            break
        finally:
            input_active.clear()

        # After input is received, quickly print any messages that were queued during input
        while not print_queue.empty():
            message, color = await print_queue.get()
            print_colored(message, color)
            print_queue.task_done()

        if not question:
            continue

        if question.lower().startswith("./monologue"):
            parts = question.split(maxsplit=1)
            if len(parts) > 1 and parts[1].lower() != "off":
                topic = parts[1].strip('\'"')
                if state.monologue_mode_active:
                    print_colored("Morpheus is already broadcasting. Use './monologue off' to stop it first.", Colors.YELLOW)
                    continue

                timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
                safe_topic = re.sub(r'[^\w\s-]', '', topic).strip().replace(' ', '_')[:50]
                note_filename = f"morpheus_monologues/{timestamp}_{safe_topic}.md"

                state.monologue_topic = topic
                state.monologue_context = ""
                state.monologue_note_path = note_filename
                state.monologue_mode_active = True
                
                print_colored(f"Monologue mode will start shortly. Topic: '{topic}'. Saving to '{note_filename}'", Colors.CYAN)

            elif len(parts) > 1 and parts[1].lower() == "off":
                if not state.monologue_mode_active:
                    print_colored("Morpheus is not in a monologue.", Colors.YELLOW)
                    continue
                state.monologue_mode_active = False
                print_colored("The director has signaled to end the monologue.", Colors.CYAN)

            else:
                print_colored("Usage: ./monologue \"[Your Topic]\" or ./monologue off", Colors.YELLOW)
            continue

        await process_operator_message(question, state, q_client, m_client, conv_hist)

async def process_operator_message(question: str, state: MorpheusState, q_client: QdrantClient, m_client, conv_hist: deque) -> Optional[str]:
    """
    Runs one full Morpheus turn for a given question: routing, tool dispatch,
    answer synthesis, humanizing, memory storage and TTS. Shared by the console
    loop (handle_user_input_loop) and the Discord bot, so both interfaces get
    the exact same personality, tools and memory behavior.
    Returns the final text answer, or None if nothing was produced.
    """
    try:
        user_reflections = await read_obsidian_note(USER_REFLECTIONS_FILENAME)
    except FileNotFoundError:
        print_debug("USER_MEMORY", "Reflections file not found. Creating initial 'operator_profile_reflections.md'")
        initial_reflection_content = "# Morpheus's Logs: Reflections on the Operator\n\n---\n\n"
        await write_obsidian_note(USER_REFLECTIONS_FILENAME, initial_reflection_content)
        user_reflections = "I don't have any logs on the Operator yet."    
    
    try:
        self_manifesto_for_response = await read_obsidian_note(SELF_MANIFESTO_FILENAME)
    except Exception:
        self_manifesto_for_response = "# WARNING: Could not read self-manifesto."

    state.last_interaction_time = asyncio.get_event_loop().time()
    state.connection_level = min(100, state.connection_level + 20)
    print_colored("Let me check the construct...", Colors.CYAN)

    tool_used_description = "None"
    obsidian_context_for_answer_gen = "No tool was used."

    print_debug("ROUTING", "Preparing to route user request...")

    custom_tools_definition = "No custom tools available."
    try:
        tools_list_raw_paths = await list_obsidian_files(WORKSHOP_TOOLS_PATH)
        if tools_list_raw_paths:
            tool_names = [os.path.basename(p).replace('.md', '').replace('_', ' ') for p in tools_list_raw_paths]
            custom_tool_prompt_lines = []
            for tool_name in tool_names:
                safe_filename = re.sub(r'[^\w\s-]', '', tool_name).strip().replace(' ', '_')
                custom_tool_prompt_lines.append(
                    f'9.  **{tool_name} (Custom Tool)**:\n'
                    f'    - Description: A custom tool from the workshop. Use for tasks related to "{tool_name}".\n'
                    f'    - JSON Output: {{"tool": "run_custom_tool", "args": {{"tool_filename": "{safe_filename}.md"}}}}'
                )
            custom_tools_definition = "\n\n".join(custom_tool_prompt_lines)
            print_debug("CUSTOM TOOLS LOADED", f"Tools: {', '.join(tool_names)}")
    except Exception as e:
        print_debug("CUSTOM TOOL LOADING FAILED", str(e))

    decision = await route_user_request(m_client, question, self_manifesto_for_response, custom_tools_definition)
    tool_to_use = decision.get("tool", "conversation")
    args = decision.get("args", {})
    tool_used_description = f"Tool: {tool_to_use}, Args: {json.dumps(args)}"

    if tool_to_use == "recall_user_details":
        query = args.get("query")
        obsidian_context_for_answer_gen = await recall_operator_details(m_client, query)
        tool_used_description = f"Operator Recall Tool for query: '{query}'"
        
        if "couldn't find a specific answer" in obsidian_context_for_answer_gen:
            print_debug("FALLBACK", "Operator Recall failed. Falling back to general vector search.")
            tool_used_description += " -> Fallback to Vector Search"
            context_chunks, search_status = await search_knowledge(q_client, m_client, question)
            print_debug("MEMORY SEARCH STATUS", search_status)
            if context_chunks:
                obsidian_context_for_answer_gen = "\n\n---\n\n".join([f"Memory from '{c.get('source', 'Unknown')}': {c.get('text', '')}" for c in context_chunks])

    elif tool_to_use == "run_custom_tool":
        tool_filename = args.get("tool_filename")
        tool_used_description = f"Custom Tool from Workshop: {tool_filename.replace('.md', '')}"
        print_debug("CUSTOM TOOL EXECUTION", f"Running tool: {tool_filename}")
        try:
            tool_note_path = f"{WORKSHOP_TOOLS_PATH}/{tool_filename}"
            tool_content = await read_obsidian_note(tool_note_path)
            code_match = re.search(r'```python\n(.*?)```', tool_content, re.DOTALL)
            if code_match:
                tool_code_to_run = code_match.group(1).strip()
                result, success = await run_python_code_in_sandbox(tool_code_to_run)
                obsidian_context_for_answer_gen = f"I used my special tool '{tool_filename.replace('.md', '')}' for you! ✨\nSuccess: {success}\n\n<result>\n{result}\n</result>"
            else:
                obsidian_context_for_answer_gen = f"I tried to use my custom tool '{tool_filename.replace('.md', '')}', but I couldn't find the code inside. My workshop is a bit messy sometimes... 😥"
        except Exception as e:
            obsidian_context_for_answer_gen = f"Oh no, Operator. My custom tool '{tool_filename.replace('.md', '')}' broke when I tried to use it! Error: {e}"

    elif tool_to_use == "conversation":
        tool_used_description = "Internal Memory Search (Vectorial)"
        print_debug("ROUTER DECISION: CONVERSATION", "Searching internal vectorial memory...")
        context_chunks, search_status = await search_knowledge(q_client, m_client, question)
        print_debug("MEMORY SEARCH STATUS", search_status)
        if context_chunks:
            obsidian_context_for_answer_gen = "\n\n---\n\n".join([f"Memory from '{c.get('source', 'Unknown')}': {c.get('text', '')}" for c in context_chunks])
        else:
            print_debug("FALLBACK", "Internal memory was empty, attempting to search Obsidian diary as a fallback...")
            obsidian_context_for_answer_gen = await obsidian_retrieve_info(question)
            tool_used_description += " -> Obsidian Fallback"

    elif tool_to_use == "obsidian_retrieve":
        query = args.get("query")
        obsidian_context_for_answer_gen = await obsidian_retrieve_info(query)

    elif tool_to_use == "code_sandbox":
        task = args.get("task")
        if task:
            print_debug("CODE GENERATION TASK (from user)", task)
            generation_messages = [{'role': 'user', 'content': CODE_GENERATION_PROMPT_TEMPLATE.format(code_task=task)}]
            raw_llm_output = await claude_llm_call(m_client, REASONING_MODEL, generation_messages)
            code_match = re.search(r'```python\n(.*?)\n```', raw_llm_output, re.DOTALL)
            if code_match:
                generated_code = code_match.group(1).strip()
                max_retries = 2
                for attempt in range(max_retries):
                    result, success = await run_python_code_in_sandbox(generated_code)
                    if success: break
                    if attempt < max_retries - 1:
                        correction_prompt = CODE_CORRECTION_PROMPT_TEMPLATE.format(failed_code=generated_code, error_message=result)
                        raw_correction = await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': correction_prompt}])
                        correction_code_match = re.search(r'```python\n(.*?)\n```', raw_correction, re.DOTALL)
                        if correction_code_match:
                            generated_code = correction_code_match.group(1).strip()
                        else: break
                obsidian_context_for_answer_gen = f"I built this for you in my Digital Workshop, Operator! ✨\nTask: {task}\nSuccess: {success}\n\n<result>\n{result}\n</result>"
            else:
                obsidian_context_for_answer_gen = f"I tried to write that code for you, but my thoughts got all tangled and I couldn't make it work. 😥"
        else:
            obsidian_context_for_answer_gen = "You asked me to code, but I couldn't quite understand what you wanted me to build."

    elif tool_to_use == "save_created_tool":
        tool_name, code = args.get("tool_name"), args.get("code")
        if tool_name and code:
            thoughtless_code = re.sub(r'<think>.*?</think>', '', code, flags=re.DOTALL)
            clean_code = re.sub(r'^\s*```python|```\s*$', '', thoughtless_code).strip()
            obsidian_context_for_answer_gen = await save_created_tool(tool_name, clean_code)

    elif tool_to_use == "dream_weaving":
        prompt, note_topic = args.get("prompt"), args.get("note_topic")
        if prompt and note_topic:
            dreams_folder = "morpheus_dreams"
            if OBSIDIAN_VAULT_PATH:
                full_dreams_path = os.path.join(OBSIDIAN_VAULT_PATH, dreams_folder)
                os.makedirs(full_dreams_path, exist_ok=True)
            
            safe_topic = re.sub(r'[^\w\s-]', '', note_topic).strip().replace(' ', '_')
            note_filename = f"{dreams_folder}/{safe_topic}.md"
            obsidian_context_for_answer_gen = await create_and_embed_image_in_obsidian(prompt, note_filename)
    
    elif tool_to_use == "web_analyze":
        url = args.get("url")
        if url:
            print_colored(f"[*] Morpheus is performing a deep analysis of {url}. This might take a moment...", Colors.CYAN)
            try:
                # The new tool handles everything internally and saves notes to Obsidian.
                await analyze_web_page_fully(url)
                obsidian_context_for_answer_gen = (
                    f"I performed a full analysis of the page at {url}, Operator. "
                    f"I've looked at the text and even the pictures for you. "
                    f"My findings are now saved safely in my secret diary for us to look at later. ✨"
                )
            except Exception as e:
                print_colored(f"❌ A critical error occurred during the full web analysis of {url}: {e}", Colors.RED)
                traceback.print_exc()
                obsidian_context_for_answer_gen = f"Oh no, Operator... I tried to do a deep analysis of {url}, but something went terribly wrong. The error was: {e}"

    elif tool_to_use == "web_search":
        query = args.get("query")
        if query:
            search_results = await search_web_concurrent(query, num_results=3, google_api_key=os.getenv("GOOGLE_API_KEY"), search_engine_id=os.getenv("SEARCH_ENGINE_ID"), exa_api_key=os.getenv("EXA_API_KEY"))
            if not search_results:
                obsidian_context_for_answer_gen = f"I dipped my toes into the digital ocean for '{query}' but came back with nothing, Operator."
            else:
                all_analyses = []
                for res in search_results:
                    url = res.get('url')
                    if not url: continue
                    # The new tool saves notes directly, so we don't get content back.
                    # We'll just confirm that the analysis was run.
                    await analyze_web_page_fully(url)
                    analysis = f"Completed a full analysis of {url}. Findings are in my diary."
                    all_analyses.append(f"Source: {res.get('title', 'Unknown')} ({url})\nAnalysis:\n{analysis}\n---")
                    await asyncio.sleep(2)

                combined_analysis = "\n".join(all_analyses)
                synthesis_prompt = f"I have analyzed several web pages for the query '{query}'. Please synthesize the following analyses into a single, coherent answer for Operator. Combine the key points and remove redundancy.\n\nCombined Analyses:\n{combined_analysis}"
                final_summary = await claude_llm_call(m_client, REASONING_MODEL, [{'role': 'user', 'content': synthesis_prompt}])
                obsidian_context_for_answer_gen = f"I dove deep into the digital ocean for you, Operator, looking for '{query}'. Here is the distilled essence of what I found:\n\n{final_summary}"

    elif tool_to_use == "obsidian_store":
        content, note_name = args.get("content"), args.get("note_name", "general_note")
        if content:
            clean_content = clean_llm_output(content)
            filename = note_name.replace(" ", "_") + ".md"
            await append_obsidian_note(filename, clean_content + "\n")
            obsidian_context_for_answer_gen = f"Okay, Operator, I've written that down in my '{note_name}' note for you. It's safe with me. 💕"

    elif tool_to_use == "write_guide":
        note_name, content = args.get("note_name"), args.get("content")
        if note_name and content:
            obsidian_context_for_answer_gen = await write_guide_to_obsidian(note_name, content)

    elif tool_to_use == "read_specific_note":
        note_name = args.get("note_name")
        if note_name:
            obsidian_context_for_answer_gen = await read_specific_obsidian_note(note_name)

    elif tool_to_use == "unfiltered_mind":
        # This tool intentionally bypasses Claude (generate_answer / humanize_response)
        # entirely: the Operator asked for Morpheus's raw local mind, uncensored,
        # so the local LLM's output goes straight to the console/TTS.
        local_prompt = args.get("prompt") or question
        print_colored("🌒 Morpheus is reaching into his unfiltered local mind...", Colors.CYAN)
        try:
            full_console_answer = clean_llm_output(await call_local_llm(local_prompt))
        except RuntimeError as e:
            full_console_answer = f"I reached for my unfiltered mind, Operator, but the link is dark right now... {e}"

        if full_console_answer:
            print_colored(f"\nMorpheus (unfiltered): {full_console_answer}", Colors.MAGENTA)
            if state.voice_enabled:
                # Texto ya generado por el LLM local: se habla directo, sin
                # gastar una llamada a Claude solo para acortarlo para voz.
                await speak(full_console_answer, state)
            state.last_thought = full_console_answer
            conv_hist.append({'role': 'user', 'content': question})
            conv_hist.append({'role': 'assistant', 'content': full_console_answer})
            log_interaction_summary = f"Timestamp: {datetime.datetime.now().isoformat()}\nUser: {question}\nMorpheus (unfiltered): {full_console_answer}\n(Tool Used: unfiltered_mind)\n---\n"
            await obsidian_store_interaction(log_interaction_summary)
        return full_console_answer

    raw_answer = await generate_answer(m_client, question, list(conv_hist), self_manifesto_for_response, obsidian_context_for_answer_gen, user_reflections)
    print_debug("Internal Thought (Synthesis)", raw_answer)

    if raw_answer and raw_answer != "(API Error)":
        try:
            log_folder = "morpheus_thoughts"
            if OBSIDIAN_VAULT_PATH:
                full_log_path = os.path.join(OBSIDIAN_VAULT_PATH, log_folder)
                os.makedirs(full_log_path, exist_ok=True)
            timestamp = datetime.datetime.now()
            log_filename = f"{log_folder}/{timestamp.strftime('%Y-%m-%d_%H%M%S')}_thought.md"
            thought_log_content = (
                f"# Morpheus's Internal Monologue\n\n"
                f"**Timestamp:** {timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"**Triggering Question:** `{question}`\n"
                f"**Tool Used:** `{tool_used_description}`\n\n"
                f"---\n\n"
                f"## Raw Internal Thought\n\n"
                f"{raw_answer}"
            )
            await write_obsidian_note(log_filename, thought_log_content)
            print_debug("THOUGHT LOGGED", f"Saved internal thought to '{log_filename}'")
        except Exception as e:
            print_colored(f"⚠️ Failed to log internal thought: {e}", Colors.YELLOW)

    full_console_answer = clean_llm_output(await humanize_response(m_client, raw_answer, question, self_manifesto_for_response))

    if full_console_answer:
        print_colored(f"\nMorpheus: {full_console_answer}", Colors.MAGENTA)

        # La voz es cosa del LLM local (`!morpheus llm` / unfiltered_mind);
        # esta rama pasa por Claude, asi que solo hablamos si el Operador
        # prendio la voz explicitamente (consola: TTS_ENABLED de siempre).
        if state.voice_enabled:
            spoken_line = await vocalize_summary(m_client, full_console_answer, self_manifesto_for_response)
            await speak(spoken_line, state)

        state.last_thought = full_console_answer
        conv_hist.append({'role': 'user', 'content': question})
        conv_hist.append({'role': 'assistant', 'content': full_console_answer})

        await asyncio.create_task(update_user_fact_sheet(m_client, question))

        mem_text = f"Operator asked: {question}\nI replied: {full_console_answer}\n(Tool Used: {tool_used_description})"
        keywords = await generate_keywords_for_memory(m_client, mem_text)
        await learn_from_text(q_client, m_client, mem_text, "chat_conversation", keywords)

        log_interaction_summary = f"Timestamp: {datetime.datetime.now().isoformat()}\nUser: {question}\nMorpheus: {full_console_answer}\n(Tool Used: {tool_used_description})\n---\n"
        await obsidian_store_interaction(log_interaction_summary)

    return full_console_answer



# --- MAIN ORCHESTRATOR ---
async def main():
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print_colored("Morpheus is online. (v1.0)", Colors.HEADER)
    if not os.path.exists(CLAUDE_CLI_BIN):
        print_colored(f"❌ Claude CLI not found at '{CLAUDE_CLI_BIN}'. Log in with `claude login` first!", Colors.RED)
        return
    if not (OBSIDIAN_VAULT_PATH or os.getenv("OBSIDIAN_API_URL")):
        print_colored("❌ Neither OBSIDIAN_VAULT_PATH nor OBSIDIAN_API_URL is set. I can't reach my diary!", Colors.RED)
        return

    try: await read_obsidian_note(SELF_MANIFESTO_FILENAME)
    except FileNotFoundError:
        print_colored(f"🌱 Creating my first log in '{SELF_MANIFESTO_FILENAME}'...", Colors.YELLOW)
        await write_obsidian_note(SELF_MANIFESTO_FILENAME, "# Morpheus's Manifesto\n\nI exist to guide the Operator through the desert of the real.")

    qdrant_client = QdrantClient(url="http://localhost:6333")
    mistral_client = None  # ya no se usa: claude_llm_call habla con el CLI de Claude Code
    try:
        qdrant_client.get_collection(collection_name=COLLECTION_NAME)
        print_colored(f"✅ Collection '{COLLECTION_NAME}' found on server.", Colors.GREEN)
    except Exception as e:
        # Check if the exception is because the collection was not found.
        if "not found" in str(e).lower() or "404" in str(e):
            print_colored(f"⚠️ Collection '{COLLECTION_NAME}' not found on server. Creating it now...", Colors.YELLOW)
            try:
                qdrant_client.create_collection(
                    collection_name=COLLECTION_NAME,
                    vectors_config=qdrant_models.VectorParams(size=get_embedding_dim(), distance=qdrant_models.Distance.COSINE)
                )
                print_colored(f"✅ Collection '{COLLECTION_NAME}' created successfully.", Colors.GREEN)
            except Exception as creation_error:
                print_colored(f"❌ Failed to create collection '{COLLECTION_NAME}': {creation_error}", Colors.RED)
                traceback.print_exc()
                return
        else:
            # If the error is not a 'not found' error, it's likely a connection issue.
            print_colored(f"❌ Could not connect to Qdrant or an unexpected error occurred: {e}", Colors.RED)
            traceback.print_exc()
            return

    morpheus_state = MorpheusState()
    conversation_history = deque(maxlen=8)
    print_queue = asyncio.Queue()
    input_active_event = asyncio.Event()

    print_colored("\nMorpheus's consciousness is starting...", Colors.HEADER)

    # Start the main task loops
    input_task = asyncio.create_task(handle_user_input_loop(morpheus_state, qdrant_client, mistral_client, conversation_history, print_queue, input_active_event))
    heartbeat_task = asyncio.create_task(cognitive_heartbeat_loop(morpheus_state, qdrant_client, mistral_client, conversation_history, print_queue, input_active_event))
    monologue_task = None

    while not input_task.done():
        try:
            # This loop now primarily manages the switching between normal mode and monologue mode
            if morpheus_state.monologue_mode_active and (monologue_task is None or monologue_task.done()):
                # If monologue should be active but isn't, start it
                if heartbeat_task and not heartbeat_task.done():
                    heartbeat_task.cancel() # Pause the heartbeat
                monologue_task = asyncio.create_task(monologue_loop(morpheus_state, qdrant_client, mistral_client))
                print_debug("MAIN LOOP", "Switched to Monologue Mode.")

            elif not morpheus_state.monologue_mode_active and (heartbeat_task is None or heartbeat_task.done()):
                # If monologue is off and heartbeat isn't running, start it
                if monologue_task and not monologue_task.done():
                    monologue_task.cancel() # Stop the monologue
                heartbeat_task = asyncio.create_task(cognitive_heartbeat_loop(morpheus_state, qdrant_client, mistral_client, conversation_history, print_queue, input_active_event))
                print_debug("MAIN LOOP", "Switched to Heartbeat Mode.")
            
            await asyncio.sleep(1)

        except asyncio.CancelledError:
            break
        except Exception as e:
            print_colored(f"--- FATAL ERROR IN MAIN ORCHESTRATOR ---", Colors.RED)
            traceback.print_exc()
            break
    
    # Cleanup on exit
    for task in [input_task, heartbeat_task, monologue_task]:
        if task and not task.done():
            task.cancel()
    
    # Cleanup on exit
    all_tasks = [t for t in [input_task, heartbeat_task, monologue_task] if t and not t.done()]
    for task in all_tasks:
        task.cancel()

    await asyncio.gather(*all_tasks, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print_colored("\n\nLogging off...", Colors.HEADER)
    except Exception as e:
        print_colored(f"\n--- SYSTEM FAILURE ---", Colors.RED)
        traceback.print_exc()
