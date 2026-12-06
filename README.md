<img src=".github/brand/header.svg" width="100%" alt="Morpheus: cybersecurity mentor agent · a Blackrose Corporation product" />

# Morpheus: cybersecurity mentor agent

**Morpheus** is a cybersecurity trainer agent with long-term memory, tools and a persona: a calm mentor who teaches "the Operator" through explanations, monologues and hands-on guidance. It runs as an interactive console and as a Discord bot.

## Architecture

- **Router:** an LLM decides which tool to use for each request (Claude for reasoning, a smaller model for simple tasks; all models configurable).
- **Long-term memory (RAG):** documents and conversations stored in a vector DB with **local embeddings** (`BAAI/bge-m3` via sentence-transformers). No external embedding API.
- **Ingestion:** PDFs, Google Drive / Google Docs links and notes go into memory (`advance_knowledge_inyector.py`, `!morpheus lee`).
- **Tools:**
  - web search and page analysis (`search_tool.py`, `web_analyzer_tool.py`)
  - Wikipedia lookup (`wiki_search_tool.py`)
  - image analysis with a vision model (`image_analizer.py`)
  - image generation through ComfyUI workflows (`image_creation_tool.py`)
  - Python code sandbox (`code_sandbox.py`)
  - Obsidian vault read/write through the Local REST API (`obsidian_tools.py`)
  - local LLM via llama.cpp for a second, offline "mind" (`local_llm_tool.py`)
  - optional voice with an XTTS server
- **Discord bot** (`morpheus_discord_bot.py`): mentions, DMs, `!morpheus imagen`, `!morpheus llm`, `!morpheus voice on|off`, `!morpheus lee`, with channel history as context.

## Run

```bash
python -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # fill in your keys
python morpheus_core.py           # console
python morpheus_discord_bot.py    # Discord
```

`remote_start.sh` / `remote_discord_start.sh` start each one inside tmux on a server.

---
<div align="center">

<img src=".github/brand/logo.svg" width="380" alt="Blackrose Corporation" />

**A Blackrose Corporation product** · founded and led by **Blackrose**, founder &amp; CEO · [github.com/alicetech-dev](https://github.com/alicetech-dev)<br>
<sub>Un producto de Blackrose Corporation · fundada y dirigida por Blackrose, fundadora y CEO</sub>

</div>
