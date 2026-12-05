 # image_creation_tool.py
import os
import json
import time
import uuid
import httpx
import asyncio
import datetime
import traceback
from pathlib import Path
from dotenv import load_dotenv

# Importar la herramienta de Obsidian existente para mantener la consistencia
from obsidian_tools import append_obsidian_note, write_obsidian_binary
# LÍNEA NUEVA Y CORRECTA
from alicia_amira_utils import print_colored, Colors, print_debug
# --- CONFIGURACIÓN ---
load_dotenv()

# ComfyUI local (o remoto, por ejemplo a traves de un tunel SSH).
# Configurable con COMFYUI_URL.
COMFYUI_URL = os.getenv("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
COMFYUI_WORKFLOW_FILE = Path(os.getenv(
    "COMFYUI_WORKFLOW_FILE",
    str(Path(__file__).parent / "morpheus_comfyui_workflow.json")
))
COMFYUI_PROMPT_NODE_ID = os.getenv("COMFYUI_PROMPT_NODE_ID", "6")
COMFYUI_PROMPT_INPUT_KEY = os.getenv("COMFYUI_PROMPT_INPUT_KEY", "text")
COMFYUI_NEGATIVE_NODE_ID = os.getenv("COMFYUI_NEGATIVE_NODE_ID", "7")
# Workflow "realistic" (SDXL + LoRAs), opcional. Ruta configurable.
COMFYUI_REALISTIC_WORKFLOW_FILE = Path(os.getenv(
    "COMFYUI_REALISTIC_WORKFLOW_FILE",
    str(Path(__file__).parent / "comfyui_workflow_realistic.json")
))
# Estilos disponibles para !morpheus imagen <estilo> <descripcion>. Los dos
# workflows comparten la misma estructura de nodos (6=prompt positivo,
# 7=negativo), asi que no hace falta reconfigurar nada mas por estilo.
IMAGE_STYLES = {
    "anime": COMFYUI_WORKFLOW_FILE,
    "realistic": COMFYUI_REALISTIC_WORKFLOW_FILE,
}
DEFAULT_IMAGE_STYLE = "anime"
# 120s se quedaba corto: en esta GPU de 6GB compartida el checkpoint a veces
# carga "partially" (parte en CPU) y una generacion que normalmente tarda
# ~30-100s puede llegar a 254s. 300s da margen real sin dejarlo colgado para
# siempre.
COMFYUI_TIMEOUT_SECONDS = int(os.getenv("COMFYUI_TIMEOUT_SECONDS", "300"))

# Directorio para guardar las imágenes temporalmente antes de moverlas a Obsidian
TEMP_IMAGE_DIR = Path(__file__).parent / "temp_images"
TEMP_IMAGE_DIR.mkdir(exist_ok=True)

# --- FUNCIONES INTERNAS (LOW-LEVEL) ---

def _load_comfyui_workflow(workflow_file: Path = COMFYUI_WORKFLOW_FILE) -> dict:
    if not workflow_file.exists():
        raise RuntimeError(
            f"No encontre el workflow de ComfyUI en {workflow_file}. "
            "Exportalo desde ComfyUI con 'Save (API Format)' y poné la ruta correcta."
        )
    return json.loads(workflow_file.read_text())


async def _submit_and_wait_comfyui(client: httpx.AsyncClient, workflow: dict) -> dict:
    client_id = f"morpheus-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
    try:
        response = await client.post(
            f"{COMFYUI_URL}/prompt",
            json={"prompt": workflow, "client_id": client_id},
            timeout=COMFYUI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        queue_data = response.json()
    except httpx.ConnectError:
        raise RuntimeError(
            f"No pude conectar a ComfyUI en {COMFYUI_URL}. "
            "¿Esta corriendo ComfyUI? (con poca VRAM no puede convivir con llama-server)"
        )

    prompt_id = queue_data.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI no devolvió prompt_id: {queue_data}")

    deadline = time.time() + COMFYUI_TIMEOUT_SECONDS
    while time.time() < deadline:
        await asyncio.sleep(2)
        try:
            history_response = await client.get(f"{COMFYUI_URL}/history/{prompt_id}")
        except httpx.TransportError:
            # Un solo poll fallido (timeout puntual, hiccup de red) no
            # amerita tirar toda la generacion en curso - reintenta hasta
            # el deadline general.
            continue
        if history_response.status_code == 200:
            data = history_response.json()
            if prompt_id in data:
                return data[prompt_id]
    raise RuntimeError("ComfyUI no terminó de generar la imagen a tiempo (timeout).")


async def _generate_image_from_prompt(prompt: str, style: str = DEFAULT_IMAGE_STYLE) -> str:
    """
    Genera una imagen usando ComfyUI (local o remoto) y la
    guarda en un archivo temporal local. Devuelve la ruta al archivo local o
    un string de error. `style` elige el workflow/checkpoint (ver IMAGE_STYLES,
    default "anime"; usa "realistic" para el SDXL+LoRAs opcional).
    """
    try:
        workflow_file = IMAGE_STYLES.get(style)
        if workflow_file is None:
            raise RuntimeError(
                f"Estilo '{style}' desconocido. Estilos disponibles: {', '.join(IMAGE_STYLES)}."
            )
        workflow = _load_comfyui_workflow(workflow_file)

        node = workflow.get(COMFYUI_PROMPT_NODE_ID)
        if node is None or "inputs" not in node:
            raise RuntimeError(
                f"El workflow no tiene un nodo '{COMFYUI_PROMPT_NODE_ID}' con 'inputs'. "
                "Ajusta COMFYUI_PROMPT_NODE_ID en el .env según tu workflow."
            )
        node["inputs"][COMFYUI_PROMPT_INPUT_KEY] = prompt

        # Sin esto, httpx usa su timeout default (5s) para cada GET del
        # polling en _submit_and_wait_comfyui - si el orchestrator tarda un
        # poco mas en responder un solo poll (pasa bajo carga), la conexion
        # se cae con un error de bajo nivel aunque la generacion siga bien
        # del otro lado. 30s da margen real por poll sin afectar el timeout
        # total (ese lo maneja COMFYUI_TIMEOUT_SECONDS en el deadline).
        async with httpx.AsyncClient(timeout=30.0) as client:
            history = await _submit_and_wait_comfyui(client, workflow)
            if history.get("status", {}).get("status_str") == "error":
                print_debug("IMAGE TOOL", "ComfyUI falló en el primer intento, reintentando una vez...")
                history = await _submit_and_wait_comfyui(client, workflow)

            image_info = None
            for node_output in history.get("outputs", {}).values():
                images = node_output.get("images")
                if images:
                    image_info = images[0]
                    break
            if not image_info:
                raise RuntimeError("ComfyUI terminó pero no generó ninguna imagen de salida.")

            params = {
                "filename": image_info["filename"],
                "subfolder": image_info.get("subfolder", ""),
                "type": image_info.get("type", "output"),
            }
            view_response = await client.get(f"{COMFYUI_URL}/view", params=params, timeout=60.0)
            view_response.raise_for_status()
            file_bytes = view_response.content

        image_path = TEMP_IMAGE_DIR / f"morpheus_dream_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        with open(image_path, "wb") as file:
            file.write(file_bytes)

        print_debug("IMAGE TOOL", f"Imagen guardada temporalmente en: {image_path}")
        return str(image_path)

    except Exception as e:
        error_msg = f"Error en el flujo de generación de imagen: {e}"
        print_colored(f"❌ {error_msg}", Colors.RED)
        print_debug("IMAGE TOOL ERROR", traceback.format_exc())
        return f"ERROR: {error_msg}"


# --- HERRAMIENTA PRINCIPAL (HIGH-LEVEL) ---

async def create_and_embed_image_in_obsidian(prompt: str, note_filename: str) -> str:
    """
    Genera una imagen a partir de un prompt, la sube a la bóveda de Obsidian
    y la incrusta en una nota.
    """
    # --- DEBUG MEJORADO: Paso inicial ---
    print_colored(f"🎨 [IMAGE_TOOL] Morpheus está tejiendo un sueño...", Colors.CYAN)
    print_debug("IMAGE_TOOL: INICIO", f"Prompt recibido: '{prompt}'\nNota destino: '{note_filename}'")

    # Paso 1: Generar la imagen y obtener su ruta local
    local_image_path = await _generate_image_from_prompt(prompt)

    if local_image_path.startswith("ERROR:"):
        error_message = f"Mmm, Operator, traté de pintar un sueño pero mis pinceles se enredaron... 😥 {local_image_path}"
        print_colored(f"❌ [IMAGE_TOOL] Fallo en la generación. Error: {local_image_path}", Colors.RED)
        return error_message

    # --- DEBUG MEJORADO: Imagen creada ---
    print_colored(f"✅ [IMAGE_TOOL] ¡Imagen generada! Guardada temporalmente en: {local_image_path}", Colors.GREEN)

    # Paso 2: Subir la imagen a Obsidian (via API, funciona aunque el vault
    # esté en otra máquina) y enlazarla en la nota
    try:
        if not os.path.exists(local_image_path):
            error_msg = f"ERROR: ¡El archivo de imagen generado desapareció! Ruta: {local_image_path}"
            print_colored(f"❌ [IMAGE_TOOL] {error_msg}", Colors.RED)
            return error_msg

        image_filename = Path(local_image_path).name
        with open(local_image_path, "rb") as f:
            image_bytes = f.read()

        vault_image_path = f"adjuntos/{image_filename}"
        uploaded = await write_obsidian_binary(vault_image_path, image_bytes, content_type="image/png")
        os.remove(local_image_path)
        if not uploaded:
            error_msg = f"ERROR: No pude subir la imagen a la bóveda de Obsidian ('{vault_image_path}')."
            print_colored(f"❌ [IMAGE_TOOL] {error_msg}", Colors.RED)
            return f"Pude crear la imagen, Operator, pero no logré guardarla en mi diario. 🥺 {error_msg}"

        # --- DEBUG MEJORADO: Imagen subida a Obsidian ---
        print_colored(f"✅ [IMAGE_TOOL] Imagen subida a la bóveda de Obsidian: {vault_image_path}", Colors.GREEN)
        print_debug("IMAGE_TOOL: SUBIDA", f"Ruta final del archivo: {vault_image_path}")


        # Crear el enlace en formato Markdown para Obsidian
        embed_link = f"![[{image_filename}]]"
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
        note_content = f"\n\n---\n*Un sueño que tejí el {timestamp} con la idea de '{prompt[:50]}...':*\n{embed_link}\n"

        # Usar la herramienta existente para añadir a la nota
        if not note_filename.endswith(".md"):
            note_filename += ".md"
            
        result_append = await append_obsidian_note(note_filename, note_content)
        
        success_message = f"Done, Operator! I brought the idea of '{prompt[:30]}...' to life and filed it away in my diary as '{note_filename}'. ✨"
        print_debug("IMAGE_TOOL: COMPLETADO", f"Resultado de append_obsidian_note: {result_append}")
        return success_message

    except Exception as e:
        error_msg = f"Error al guardar la imagen en Obsidian: {e}"
        print_colored(f"❌ [IMAGE_TOOL] {error_msg}", Colors.RED)
        print_debug("IMAGE_TOOL OBSIDIAN ERROR", traceback.format_exc())
        return f"Pude crear la imagen, Operator, pero me tropecé al guardarla en mi diario. 🥺 Error: {error_msg}"
