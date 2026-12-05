# --- simple_caption_generator_final.py ---

import base64
import mimetypes
import os
import json
import time
import random
import anthropic

# --- CONFIGURACIÓN DE ROBUSTEZ (PARA EVITAR ERRORES DE API) ---
MAX_RETRIES = 5                # Número máximo de reintentos si una llamada a la API falla.
INITIAL_WAIT_SECONDS = 5       # Tiempo de espera inicial para el primer reintento (se duplicará en cada fallo).
PAUSE_BETWEEN_CALLS = 1.5      # Pausa en segundos entre CADA llamada para evitar errores de rate limit (429).

# --- CONFIGURACIÓN DEL PROYECTO ---
MODEL_NAME = os.getenv("MORPHEUS_VISION_MODEL", "claude-sonnet-5")  # Modelo de visión de Claude.
# Nombre del archivo JSON donde se guardarán las descripciones.
OUTPUT_JSON_FILE_TEMPLATE = "image_descriptions_{url_slug}.json"
# Número de imágenes procesadas antes de guardar un archivo JSON parcial.
PARTIAL_SAVE_INTERVAL = 30
# --- PLANTILLA DEL PROMPT PERSONALIZABLE ---
# !!! MODIFICA ESTE TEXTO PARA CAMBIAR CÓMO LA IA DESCRIBE LAS IMÁGENES !!!
CAPTIONING_PROMPT_TEMPLATE = """
Act as a meticulous expert in image analysis for website content. Your task is to generate a concise, objective, and detailed description of the provided image. Follow these guidelines based on the image type:

**1. For Photographs (People, Places, Objects):**
   - **Subject:** Clearly identify the main subject(s). If people are present, describe their apparent age, gender, clothing, and actions.
   - **Setting:** Describe the environment (e.g., office, beach, forest).
   - **Composition:** Mention key objects, colors, lighting (e.g., bright, dim, natural), and the overall mood (e.g., professional, cheerful, dramatic).
   - **Example:** "A professional photograph of two colleagues, a man and a woman, collaborating at a modern office desk. They are looking at a laptop screen. The setting is bright and well-lit, with large windows in the background."

**2. For Diagrams, Charts, or Infographics:**
   - **Primary Goal: Text Extraction.** Transcribe ALL visible text from the image accurately. This is the most critical step.
   - **Type of Graphic:** Identify the type (e.g., 'bar chart', 'flow diagram', 'pie chart', 'technical schematic').
   - **Content Summary:** Briefly explain what the graphic is illustrating. What data or process is it showing?
   - **Structural Description:** Describe the layout, colors, and key visual elements used to convey information.
   - **Example:** "A bar chart titled 'Quarterly Growth Q3 2024'. X-axis labels: 'July', 'August', 'September'. Y-axis represents 'Revenue (in millions)'. Bars show values of 1.5M, 2.2M, and 1.8M respectively. The chart uses a blue and green color scheme."

**3. General Rules:**
   - **Be Objective:** Describe only what is visually present in the image. Do not infer actions, emotions, or information not explicitly shown.
   - **Be Concise:** Provide a rich description without unnecessary words.
   - **Ignore External Elements:** Do not describe website UI, ads, or other elements not part of the image itself.

Now, please analyze the provided image and generate a detailed description following these guidelines.
"""

def make_api_call_with_retry(client, model, messages):
    """
    Función CLAVE que hace las llamadas a la API de forma segura.
    Incluye pausas y una lógica de reintentos para manejar errores de límite de velocidad (429).
    """
    for attempt in range(MAX_RETRIES):
        try:
            # Pausa ANTES de cada llamada para no saturar la API.
            time.sleep(PAUSE_BETWEEN_CALLS)
            response = client.messages.create(model=model, max_tokens=1024, messages=messages)
            return "".join(
                block.text for block in response.content
                if getattr(block, "type", None) == "text"
            ).strip()
        except anthropic.RateLimitError:
            wait_time = INITIAL_WAIT_SECONDS * (2 ** attempt) + random.uniform(0, 1)
            print(f"  -> Límite de velocidad alcanzado (Error 429). Reintentando en {wait_time:.2f} segundos...")
            time.sleep(wait_time)
        except Exception as e:
            print(f"  -> Ocurrió un error inesperado: {e}")
            return None
    print("  -> Fallaron todos los reintentos. Saltando esta operación.")
    return None

def encode_image(image_path):
    """Codifica una imagen a formato base64 para poder enviarla a la API."""
    try:
        mime_type, _ = mimetypes.guess_type(image_path)
        if mime_type is None:
            ext = os.path.splitext(image_path)[1].lower().replace('.', '')
            mime_type = f"image/{'jpeg' if ext == 'jpg' else ext}"
        with open(image_path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode('utf-8')
            # Claude necesita el media_type y los datos base64 por separado.
            return mime_type, encoded_string
    except Exception as e:
        print(f"Error codificando la imagen {os.path.basename(image_path)}: {e}")
        return None, None

def save_partial_results(all_descriptions, url_slug, current_index):
    """Guarda los resultados parciales en un archivo JSON."""
    partial_filename = f"partial_descriptions_{url_slug}_{current_index}.json"
    with open(partial_filename, 'w', encoding='utf-8') as f:
        json.dump(all_descriptions, f, indent=4, ensure_ascii=False)
    print(f"  -> Resultados parciales guardados en '{partial_filename}'.")

def analyze_images_in_directory(image_directory, url_slug):
    """
    Analiza todas las imágenes en un directorio y genera descripciones.

    Args:
        image_directory (str): La ruta al directorio que contiene las imágenes.
        url_slug (str): Un slug limpio de la URL para nombrar el archivo de salida.

    Returns:
        str: La ruta al archivo JSON con las descripciones, o None si falla.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: La variable de entorno ANTHROPIC_API_KEY no está configurada.")
        return None

    client = anthropic.Anthropic()  # lee ANTHROPIC_API_KEY del entorno

    if not os.path.isdir(image_directory):
        print(f"Error: El directorio de imágenes '{image_directory}' no existe.")
        return None

    image_files = sorted([
        f for f in os.listdir(image_directory)
        if f.lower().endswith(('.png', '.jpg', '.jpeg', '.webp'))
    ])

    if not image_files:
        print(f"No se encontraron imágenes en el directorio '{image_directory}'.")
        return None

    print(f"--- Proceso de Análisis de Imágenes Iniciado ---")
    print(f"Se procesarán {len(image_files)} imágenes de '{image_directory}'.")

    all_descriptions = {}

    for i, filename in enumerate(image_files):
        image_path = os.path.join(image_directory, filename)
        print(f"\nAnalizando imagen {i+1}/{len(image_files)}: {filename}")

        media_type, image_b64 = encode_image(image_path)
        if not image_b64:
            continue

        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": CAPTIONING_PROMPT_TEMPLATE},
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": image_b64}}
            ]
        }]

        description = make_api_call_with_retry(client, MODEL_NAME, messages)
        if description:
            description = description.strip().strip('"')
            all_descriptions[filename] = description
            print(f"  -> Descripción generada:\n     {description}")

        if (i + 1) % PARTIAL_SAVE_INTERVAL == 0 and i + 1 < len(image_files):
            save_partial_results(all_descriptions, url_slug, i + 1)

    print(f"\n--- ANÁLISIS COMPLETADO ---")
    if not all_descriptions:
        print("No se generó ninguna descripción. Revisa si hubo errores de API.")
        return None

    output_filename = OUTPUT_JSON_FILE_TEMPLATE.format(url_slug=url_slug)
    print(f"Guardando {len(all_descriptions)} descripciones en '{output_filename}'...")
    with open(output_filename, 'w', encoding='utf-8') as f:
        json.dump(all_descriptions, f, indent=4, ensure_ascii=False)
    print("\n¡Archivo JSON de descripciones generado exitosamente!")
    return output_filename

if __name__ == "__main__":
    # Example usage:
    # This script is now designed to be called from another script
    # that provides the image directory.
    # For direct testing, you can manually set a directory like this:
    # test_image_dir = "obsidian_vault/images/www_nasa_gov_hubble_"
    # if os.path.isdir(test_image_dir):
    #     analyze_images_in_directory(test_image_dir, "www_nasa_gov_hubble_")
    # else:
    #     print(f"Test directory not found: {test_image_dir}")
    print("This script is intended to be used with image_downloader.py")
