# morpheus_discord_bot.py
"""
Morpheus como bot de Discord: mismo router, mismas herramientas (Obsidian,
RAG vectorial, ComfyUI, LLM local, code sandbox, web search/analyze) y misma
personalidad que la consola (morpheus_core.py), pero recibiendo preguntas
desde Discord en vez de aioconsole.

Es una aplicacion de Discord separada, con su propio token.

Responde:
- En DMs, a cualquier mensaje.
- En canales de servidor, cuando lo mencionan (@Morpheus) o con el prefijo
  de comando `!morpheus <pregunta>` (va por el router completo de Claude).
- `!morpheus imagen [anime|realistic] <descripcion>`: genera y postea la
  imagen directo con ComfyUI, sin pasar por Claude. Sin estilo, usa "anime" por
  defecto.
- `!morpheus llm <mensaje>`: responde con el LLM local sin filtros, sin
  pasar por Claude.
- `!morpheus voice on|off`: prende/apaga la voz para este canal. Solo aplica
  a `!morpheus llm` (texto generado por el LLM local) - al pedir audio, el
  orquestador de la maquina con GPU apaga llama.cpp y prende XTTS para
  sintetizar, y Morpheus manda el .wav como adjunto. Arranca apagada.
- `!morpheus lee` (con un PDF adjunto), `!morpheus lee <link-drive> [nombre]`
  o `!morpheus lee <link-google-docs> [nombre]`: ingesta el documento en la
  memoria vectorial de Morpheus (embeddings locales, misma coleccion que usa
  el router de Claude y `!morpheus llm`), para RAG sobre su contenido
  despues. El link (Drive o Docs) debe ser publico ("cualquiera con el
  enlace").
- `!morpheus search <tema>`: busca en Wikipedia y postea resumen + imagen.
- `!morpheus anota <texto>`: guarda una nota nueva en Obsidian
  (carpeta Morpheus_Notas).
- `!morpheus lista`: lista los nombres de las notas guardadas.
- `!morpheus buscarnota <palabra clave>`: busca esa palabra en el contenido
  de las notas guardadas.
Si DISCORD_ALLOWED_CHANNEL_IDS esta seteado, solo responde en esos canales
(ademas de las DMs).
"""
import os
import re
import asyncio
import traceback
from collections import deque

import discord
from dotenv import load_dotenv
from qdrant_client import QdrantClient, models as qdrant_models

from morpheus_core import (
    MorpheusState,
    process_operator_message,
    synthesize_speech_to_files,
    search_knowledge,
    learn_from_pdf_bytes,
    learn_from_drive_pdf,
    learn_from_google_doc,
    DRIVE_URL_RE,
    GOOGLE_DOCS_URL_RE,
    COLLECTION_NAME,
    CLAUDE_CLI_BIN,
)
from obsidian_tools import write_obsidian_note, list_obsidian_files, read_obsidian_note
from local_embeddings import get_embedding_dim
from morpheus_utils import print_colored, Colors, print_debug
from local_llm_tool import call_local_llm
from image_creation_tool import (
    _generate_image_from_prompt as generate_image_file,
    IMAGE_STYLES,
    DEFAULT_IMAGE_STYLE,
)
from wiki_search_tool import search_wikipedia

load_dotenv()

DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN")
DISCORD_ALLOWED_CHANNEL_IDS = {
    int(cid.strip())
    for cid in os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", "").split(",")
    if cid.strip().isdigit()
}
DISCORD_MAX_MESSAGE_LEN = 1900  # margen bajo el limite de 2000 de Discord
COMMAND_PREFIX = "!morpheus"
# Cuantos mensajes previos del canal se traen como contexto real (lo que
# escribieron otros usuarios, no solo lo que Morpheus le contesto al
# Operador) .
DISCORD_HISTORY_LIMIT = int(os.getenv("DISCORD_HISTORY_LIMIT", "20"))

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

qdrant_client: QdrantClient | None = None
anthropic_client = None  # ya no se usa: process_operator_message habla con el CLI de Claude Code

# Estado y memoria conversacional por canal (cada canal es una "conversacion"
# independiente con Morpheus; la memoria vectorial/Obsidian es compartida).
conversation_histories: dict[int, deque] = {}
morpheus_states: dict[int, MorpheusState] = {}

# process_operator_message toca estado compartido (conv_hist, escrituras a
# Obsidian); serializamos los turnos para evitar carreras si llegan varios
# mensajes a la vez.
processing_lock = asyncio.Lock()


def _ensure_qdrant_collection():
    try:
        qdrant_client.get_collection(collection_name=COLLECTION_NAME)
        print_colored(f"✅ Collection '{COLLECTION_NAME}' found on server.", Colors.GREEN)
    except Exception as e:
        if "not found" in str(e).lower() or "404" in str(e):
            print_colored(f"⚠️ Collection '{COLLECTION_NAME}' not found. Creating it now...", Colors.YELLOW)
            qdrant_client.create_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=qdrant_models.VectorParams(size=get_embedding_dim(), distance=qdrant_models.Distance.COSINE),
            )
            print_colored(f"✅ Collection '{COLLECTION_NAME}' created successfully.", Colors.GREEN)
        else:
            raise


@client.event
async def on_ready():
    global qdrant_client
    qdrant_client = QdrantClient(url="http://localhost:6333")
    _ensure_qdrant_collection()
    print_colored(f"🌒 Morpheus is online on Discord as {client.user}", Colors.HEADER)


def _strip_mentions(content: str, message: discord.Message) -> str:
    for mention in message.mentions:
        content = content.replace(f"<@{mention.id}>", "").replace(f"<@!{mention.id}>", "")
    return content.strip()


async def _fetch_channel_history(channel, before_message, limit: int = DISCORD_HISTORY_LIMIT) -> list[dict]:
    """
    Trae los ultimos `limit` mensajes reales del canal (de cualquier usuario,
    no solo los que le hablaron a Morpheus) para que tenga contexto de la
    conversacion real.
    """
    turns = []
    try:
        async for prev in channel.history(limit=limit, before=before_message):
            text = prev.content.strip()
            if not text:
                continue
            if prev.author.id == client.user.id:
                turns.append({"role": "assistant", "content": text})
            else:
                turns.append({"role": "user", "content": f"{prev.author.display_name}: {text}"})
    except discord.HTTPException:
        pass
    turns.reverse()
    return turns


@client.event
async def on_message(message: discord.Message):
    if message.author.bot or client.user is None:
        return

    is_dm = isinstance(message.channel, discord.DMChannel)
    is_mentioned = client.user in message.mentions
    is_command = message.content.strip().lower().startswith(COMMAND_PREFIX)

    if not is_dm and not is_mentioned and not is_command:
        return
    if not is_dm and DISCORD_ALLOWED_CHANNEL_IDS and message.channel.id not in DISCORD_ALLOWED_CHANNEL_IDS:
        return

    if is_command:
        command_body = message.content.strip()[len(COMMAND_PREFIX):].strip()
    else:
        command_body = None
        question = _strip_mentions(message.content, message)

    channel_key = message.channel.id
    if channel_key not in conversation_histories:
        conversation_histories[channel_key] = deque(maxlen=DISCORD_HISTORY_LIMIT)
        morpheus_states[channel_key] = MorpheusState()
        morpheus_states[channel_key].voice_enabled = False  # arranca apagada en Discord

    conv_hist = conversation_histories[channel_key]
    state = morpheus_states[channel_key]

    # Atajos directos: van derecho a ComfyUI / al LLM local, sin pasar por el router
    # de Claude (mas rapido y no gasta cuota de Claude).
    if command_body and command_body.lower().startswith("voice "):
        setting = command_body[len("voice "):].strip().lower()
        if setting == "on":
            state.voice_enabled = True
            await message.channel.send("🎤 Voz activada para `!morpheus llm` en este canal.")
        elif setting == "off":
            state.voice_enabled = False
            await message.channel.send("🔇 Voz desactivada en este canal.")
        else:
            await message.channel.send("Uso: `!morpheus voice on` o `!morpheus voice off`")
        return

    if command_body and command_body.lower().startswith("imagen "):
        rest = command_body[len("imagen "):].strip()
        style = DEFAULT_IMAGE_STYLE
        first_word, _, remainder = rest.partition(" ")
        if first_word.lower() in IMAGE_STYLES:
            style = first_word.lower()
            prompt = remainder.strip()
        else:
            prompt = rest
        if not prompt:
            await message.channel.send(
                f"Uso: `!morpheus imagen [{'|'.join(IMAGE_STYLES)}] <descripcion>` (sin estilo, usa '{DEFAULT_IMAGE_STYLE}')."
            )
            return
        async with message.channel.typing():
            local_path = await generate_image_file(prompt, style=style)
        if local_path.startswith("ERROR:"):
            await message.channel.send(f"Mmm, traté de pintar un sueño para vos pero mis pinceles se enredaron... 😥 {local_path}")
        else:
            await message.channel.send(file=discord.File(local_path), content=f"🌒 *{prompt[:100]}*")
            try:
                os.remove(local_path)
            except OSError:
                pass
        return

    if command_body and command_body.lower().startswith("llm "):
        prompt = command_body[len("llm "):].strip()
        if not prompt:
            await message.channel.send("Uso: `!morpheus llm <mensaje>`")
            return
        async with message.channel.typing():
            try:
                # Historial acotado (6 mensajes, 300 caracteres c/u) para este
                # comando: es el camino "rapido" al LLM local, que en esta GPU
                # compartida procesa el prompt a ~14 tok/s -- pasarle todo
                # DISCORD_HISTORY_LIMIT (20 mensajes, potencialmente con
                # bloques de codigo largos) puede hacer que el prompt tarde
                # mas de lo que el tunel de Cloudflare espera antes de
                # cortar la conexion con un 524.
                history_turns = [
                    {**turn, "content": turn["content"][:300]}
                    for turn in await _fetch_channel_history(message.channel, message, limit=6)
                ]
                # RAG: si hay algo relevante en lo que Morpheus aprendio (libros
                # ingeridos con !morpheus lee, memorias, etc.) se lo paso como
                # contexto extra antes del pedido real. Acotado (top_k=2,
                # 500 caracteres por fragmento) por la misma razon.
                context_chunks, _ = await search_knowledge(qdrant_client, anthropic_client, prompt, top_k=2)
                if context_chunks:
                    context_text = "\n\n---\n\n".join(
                        f"De '{c.get('source', 'desconocido')}': {c.get('text', '')[:500]}" for c in context_chunks
                    )
                    history_turns = history_turns + [
                        {"role": "user", "content": f"Contexto de referencia de mi memoria (usalo solo si es relevante):\n{context_text}"},
                        {"role": "assistant", "content": "Entendido, lo tengo presente."},
                    ]
                answer = await call_local_llm(prompt, history_turns=history_turns)
            except RuntimeError as e:
                answer = f"Mi mente sin filtro está a oscuras ahora mismo... {e}"

            audio_files = []
            if state.voice_enabled and answer:
                # Ciclo GPU: pedir esto le dice al orquestador de la PC de
                # GPU que apague llama.cpp y prenda XTTS para sintetizar.
                audio_files = await synthesize_speech_to_files(answer, state)

        for i in range(0, len(answer), DISCORD_MAX_MESSAGE_LEN):
            await message.channel.send(answer[i:i + DISCORD_MAX_MESSAGE_LEN])
        for path in audio_files:
            try:
                await message.channel.send(file=discord.File(path))
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
        return

    if command_body and (command_body.lower() == "lee" or command_body.lower().startswith("lee ")):
        rest = command_body[len("lee"):].strip()
        pdf_attachments = [a for a in message.attachments if a.filename.lower().endswith(".pdf")]
        drive_match = DRIVE_URL_RE.search(rest) if rest else None
        docs_match = GOOGLE_DOCS_URL_RE.search(rest) if rest else None

        if not pdf_attachments and not drive_match and not docs_match:
            await message.channel.send(
                "Uso: `!morpheus lee` adjuntando un PDF, `!morpheus lee <link-de-google-drive> [nombre]`, "
                "o `!morpheus lee <link-de-google-docs> [nombre]`."
            )
            return

        async with message.channel.typing():
            for attachment in pdf_attachments:
                source = rest if rest else attachment.filename
                await message.channel.send(f"Leyendo **{source}**... esto puede tardar unos minutos con libros largos.")
                try:
                    pdf_bytes = await attachment.read()
                    result = await learn_from_pdf_bytes(qdrant_client, anthropic_client, pdf_bytes, source=source)
                except Exception as e:
                    result = f"No pude terminar de leer '{source}': {e}"
                await message.channel.send(result)

            if drive_match:
                drive_url = drive_match.group(0)
                name_rest = rest[drive_match.end():].strip()
                source = name_rest if name_rest else f"documento-{message.id}"
                await message.channel.send(f"Descargando y leyendo **{source}** desde Drive... esto puede tardar unos minutos.")
                result = await learn_from_drive_pdf(qdrant_client, anthropic_client, drive_url, source=source)
                await message.channel.send(result)

            if docs_match:
                doc_url = docs_match.group(0)
                name_rest = rest[docs_match.end():].strip()
                source = name_rest if name_rest else f"documento-{message.id}"
                await message.channel.send(f"Descargando y leyendo **{source}** desde Google Docs... esto puede tardar unos minutos.")
                result = await learn_from_google_doc(qdrant_client, anthropic_client, doc_url, source=source)
                await message.channel.send(result)
        return

    if command_body and command_body.lower().startswith("search "):
        topic = command_body[len("search "):].strip()
        if not topic:
            await message.channel.send("Uso: `!morpheus search <tema>`")
            return
        async with message.channel.typing():
            resultado = await search_wikipedia(topic)
        if not resultado:
            await message.channel.send(f"No encontré nada sobre '{topic}'.")
            return
        embed = discord.Embed(title=resultado["title"], description=resultado["extract"])
        embed.set_footer(text="fuente: Wikipedia")
        if resultado["image_url"]:
            embed.set_image(url=resultado["image_url"])
        contenido = None
        if resultado["alternatives"]:
            contenido = "También: " + ", ".join(resultado["alternatives"])
        await message.channel.send(content=contenido, embed=embed)
        return

    if command_body and command_body.lower().startswith("anota "):
        texto = command_body[len("anota "):].strip()
        if not texto:
            await message.channel.send("Uso: `!morpheus anota <texto>`")
            return
        try:
            existing = await list_obsidian_files(subfolder="Morpheus_Notas")
        except Exception as e:
            await message.channel.send(f"No pude guardar la nota: {e}")
            return
        # Nombre opaco (alice_memoriaNN.md) que no revele el contenido -- la
        # info va adentro del archivo, no en el nombre. Numero siguiente al
        # mayor ya usado.
        used_numbers = [
            int(m.group(1))
            for f in existing
            if (m := re.search(r"alice_memoria(\d+)\.md$", os.path.basename(f)))
        ]
        next_n = (max(used_numbers) + 1) if used_numbers else 1
        filename = f"alice_memoria{next_n:02d}.md"
        note_path = f"Morpheus_Notas/{filename}"
        timestamp = discord.utils.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        content = f"<!-- {timestamp} -->\n\n{texto}\n"
        try:
            await write_obsidian_note(note_path, content)
            await message.channel.send(f"Anotado como `{filename}`.")
        except Exception as e:
            await message.channel.send(f"No pude guardar la nota: {e}")
        return

    if command_body and command_body.lower() == "lista":
        try:
            files = await list_obsidian_files(subfolder="Morpheus_Notas")
        except Exception as e:
            await message.channel.send(f"No pude leer mis notas: {e}")
            return
        if not files:
            await message.channel.send("Todavía no tengo notas guardadas (`!morpheus anota <texto>` para crear una).")
            return
        nombres = "\n".join(f"- {os.path.basename(f)}" for f in sorted(files))
        respuesta = f"Mis notas:\n{nombres}"
        for i in range(0, len(respuesta), DISCORD_MAX_MESSAGE_LEN):
            await message.channel.send(respuesta[i:i + DISCORD_MAX_MESSAGE_LEN])
        return

    if command_body and command_body.lower().startswith("buscarnota "):
        keyword = command_body[len("buscarnota "):].strip().lower()
        if not keyword:
            await message.channel.send("Uso: `!morpheus buscarnota <palabra clave>`")
            return
        async with message.channel.typing():
            try:
                files = await list_obsidian_files(subfolder="Morpheus_Notas")
            except Exception as e:
                await message.channel.send(f"No pude buscar en mis notas: {e}")
                return
            coincidencias = []
            for f in files:
                try:
                    content = await read_obsidian_note(f)
                except Exception:
                    continue
                if content and keyword in content.lower():
                    idx = content.lower().find(keyword)
                    snippet = content[max(0, idx - 40):idx + 80].strip().replace("\n", " ")
                    coincidencias.append(f"- **{os.path.basename(f)}**: ...{snippet}...")
        if not coincidencias:
            await message.channel.send(f"No encontré notas con '{keyword}'.")
            return
        respuesta = "\n".join(coincidencias)
        for i in range(0, len(respuesta), DISCORD_MAX_MESSAGE_LEN):
            await message.channel.send(respuesta[i:i + DISCORD_MAX_MESSAGE_LEN])
        return

    question = command_body if command_body is not None else question
    if not question:
        return

    try:
        async with message.channel.typing():
            async with processing_lock:
                if not is_dm:
                    # Refresca con los mensajes reales del canal (de
                    # cualquiera, no solo lo que Morpheus ya se acuerda de
                    # sus propios turnos) antes de responder.
                    conv_hist.clear()
                    conv_hist.extend(await _fetch_channel_history(message.channel, message))
                answer = await process_operator_message(question, state, qdrant_client, anthropic_client, conv_hist)
    except Exception as e:
        print_debug("DISCORD_BOT_ERROR", traceback.format_exc())
        await message.channel.send(f"Something broke in the construct, Operator... 😥 ({e})")
        return

    if answer:
        for i in range(0, len(answer), DISCORD_MAX_MESSAGE_LEN):
            await message.channel.send(answer[i:i + DISCORD_MAX_MESSAGE_LEN])


def main():
    if not DISCORD_BOT_TOKEN:
        raise RuntimeError("DISCORD_BOT_TOKEN no está configurado en .env")
    if not os.path.exists(CLAUDE_CLI_BIN):
        raise RuntimeError(f"Claude CLI no encontrado en '{CLAUDE_CLI_BIN}'. Hace falta `claude login` primero.")
    client.run(DISCORD_BOT_TOKEN)


if __name__ == "__main__":
    main()
