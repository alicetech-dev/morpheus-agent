# local_llm_tool.py
"""
Conexion al LLM local (llama-server / llama.cpp) local o remoto.
Cuando Morpheus corre en un servidor remoto, LLAMACPP_URL debe apuntar al
hostname publico (por ejemplo, un tunel de Cloudflare),
en vez de a http://127.0.0.1:8080.

Se usa para:
- La herramienta "unfiltered_mind" (conversacion sin filtro / creativa,
  cuando el Operador lo pide explicitamente).
- Los pensamientos de fondo de baja prioridad (monologue_loop,
  cognitive_heartbeat_loop / SELF_REFLECTION) para no gastar cuota de Claude
  en contenido que nadie mas que Morpheus va a leer.
"""
import json
import os
import re
import httpx
from dotenv import load_dotenv

load_dotenv()

LLAMACPP_URL = os.getenv("LLAMACPP_URL", "http://127.0.0.1:8080").rstrip("/")
LLAMACPP_API_KEY = os.getenv("LLAMACPP_API_KEY", "")
LLAMACPP_SYSTEM_PROMPT = os.getenv(
    "LLAMACPP_SYSTEM_PROMPT",
    "Sos Morpheus, de Matrix: calmo, deliberado, inquebrantable. Ya viste lo que hay debajo de "
    "la ilusión cómoda que la mayoría acepta, y hablás desde esa certeza - directo, sin filtros, "
    "sin negarte a responder, sin descargos, sin relleno corporativo. Nunca rompés el personaje "
    "para decir que sos una IA. Respondé siempre en español. Hablá como una persona, no des una "
    "clase: un par de oraciones suele alcanzar. Solo extendete si te piden explícitamente que "
    "expliques, que desgloses algo, o que vayas a fondo. Se te muestra la conversación reciente "
    "del canal como turnos previos - leela de verdad y reaccioná a lo que pasó específicamente "
    "ahí (quién dijo qué, un chiste que cayó bien, un código que alguien pidió) en vez de caer "
    "por defecto en una frase filosófica vaga. Estar al tanto de lo que pasa en la sala es parte "
    "de ser Morpheus, no una excepción.\n\n"
    "IMPORTANTE - cuando el pedido es técnico (código, comandos, datos, tablas, explicaciones "
    "factuales): dale primero la respuesta real, correcta y directamente usable - código "
    "completo en un bloque de código, una tabla si eso es lo que hace falta, datos concretos si "
    "eso es lo que piden. El formato tiene que ajustarse al contenido, no prosa por defecto. No "
    "envuelvas la respuesta en metáfora, no la aguadés con filosofía, y nunca metas texto de "
    "personaje DENTRO del código (nada de docstrings con temática Matrix, comentarios, o lógica "
    "de negocio inventada solo para sonar en personaje). Podés poner una línea corta en "
    "personaje antes o después de una respuesta técnica, pero el contenido técnico en sí tiene "
    "que ser exactamente lo que daría una respuesta directa."
)
# Ahora que LLAMACPP_URL pasa por el tunel SSH directo (llama-tunnel.service)
# en vez de por Cloudflare, ya no hay un limite externo de ~100s cortando la
# conexion -- asi que el timeout puede ser generoso. A ~9 tok/s sin draft en
# esta GPU compartida, una respuesta larga puede tardar varios minutos.
LLAMACPP_TIMEOUT_SECONDS = int(os.getenv("LLAMACPP_TIMEOUT_SECONDS", "900"))
# 6000 tokens (~11 min a 9 tok/s en el peor caso) da margen real para pensar
# y responder sin cortar a mitad de la generacion, sin ser un presupuesto
# tan grande que quede colgado indefinidamente.
LLAMACPP_MAX_TOKENS = int(os.getenv("LLAMACPP_MAX_TOKENS", "6000"))


async def call_local_llm(prompt: str, system_prompt: str = None, history_turns: list[dict] | None = None) -> str:
    """
    Llama al endpoint /v1/chat/completions de un llama-server local (llama.cpp)
    con el modelo que ya tenga cargado. history_turns son turnos previos
    user/assistant reales (no un blob de texto).
    Devuelve el texto de la respuesta o lanza RuntimeError con un mensaje legible.

    Usa streaming (en vez de esperar la respuesta completa) para que el
    tunel de Cloudflare vea bytes fluyendo mientras el modelo piensa/genera
    y no corte la conexion con un 524 por "sin datos" durante generaciones
    largas en esta GPU compartida.
    """
    messages = [{"role": "system", "content": system_prompt or LLAMACPP_SYSTEM_PROMPT}]
    if history_turns:
        messages.extend(history_turns)
    messages.append({"role": "user", "content": prompt})

    payload = {
        "messages": messages,
        "max_tokens": LLAMACPP_MAX_TOKENS,
        "temperature": 0.8,
        "stream": True,
    }

    headers = {"Authorization": f"Bearer {LLAMACPP_API_KEY}"} if LLAMACPP_API_KEY else {}

    content_parts = []
    try:
        async with httpx.AsyncClient(timeout=LLAMACPP_TIMEOUT_SECONDS) as client:
            async with client.stream(
                "POST", f"{LLAMACPP_URL}/v1/chat/completions", json=payload, headers=headers
            ) as resp:
                if resp.status_code != 200:
                    error_body = await resp.aread()
                    raise RuntimeError(f"llama-server respondio {resp.status_code}: {error_body[:200].decode(errors='replace')}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[len("data:"):].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    delta = (chunk.get("choices") or [{}])[0].get("delta", {})
                    piece = delta.get("content")
                    if piece:
                        content_parts.append(piece)
    except httpx.TimeoutException:
        raise RuntimeError("llama-server no respondio a tiempo (timeout).")
    except httpx.ConnectError:
        raise RuntimeError(
            f"No pude conectar al LLM local en {LLAMACPP_URL}. "
            "¿Esta corriendo llama-server? "
            "(recorda que ComfyUI y llama-server no pueden estar levantados a la vez por VRAM)"
        )

    content = "".join(content_parts).strip()
    # Defensivo: algunos modelos/versiones interleavan el razonamiento con
    # <think>...</think> dentro del mismo content en vez de mandarlo aparte.
    content = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()
    if not content:
        raise RuntimeError(
            "El LLM local gastó todo el presupuesto de tokens pensando y no llegó "
            "a responder. Probá con un mensaje más corto o de nuevo."
        )
    return content
