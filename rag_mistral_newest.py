# rag_mistral_newest.py
"""
Módulo de Lógica RAG (Retrieval-Augmented Generation) que utiliza embeddings LOCALES
(ver local_embeddings.py) y Qdrant para el almacenamiento y búsqueda vectorial.

Este módulo ha sido restaurado a su lógica original y adaptado para aceptar clientes
pre-inicializados de Mistral y Qdrant, según la arquitectura del agente.
"""

import os
import uuid
import traceback
import asyncio
from local_embeddings import embed_texts, get_embedding_dim
from qdrant_client import QdrantClient, models
from typing import List, Optional
import fitz  # PyMuPDF

# --- CONFIGURACIÓN DEL MÓDULO ---
# El script principal (run_ollama.py) se encarga de las variables de entorno.

# Constantes del modelo y la colección
# NOTA: El nombre de la colección se alinea con el agente principal (Morpheus).
COLLECTION_NAME = "morpheus_files_collection"
# Los embeddings ahora son locales (ver local_embeddings.py); la dimension
# se deriva del modelo activo con get_embedding_dim().


# --- FUNCIONES DE AYUDA (Sin cambios) ---

def split_text_into_chunks(text: str, max_chunk_size: int = 100, overlap: int = 20) -> list:
    """Divide texto en chunks con solapamiento."""
    if not text or not text.strip(): return []
    if len(text) <= max_chunk_size: return [text]
    chunks, start = [], 0
    while start < len(text):
        end = start + max_chunk_size
        chunks.append(text[start:end])
        start += max_chunk_size - overlap
    return chunks


def get_deterministic_id(source: str, chunk_index: int) -> str:
    """Genera un UUIDv5 determinista para un chunk específico."""
    namespace = uuid.UUID('6ba7b810-9dad-11d1-80b4-00c04fd430c8')
    unique_name = f"{source}_{chunk_index}"
    return str(uuid.uuid5(namespace, unique_name))


# --- FUNCIONES PÚBLICAS (ADAPTADAS A LA ARQUITECTURA DEL AGENTE) ---

async def learn_from_files(
        file_paths: List[str], **kwargs
) -> str:
    """
    Aprende de una lista de archivos, procesa, genera embeddings con Mistral
    y los guarda en la base de datos vectorial Qdrant.
    """
    qdrant_client = kwargs.get("qdrant_client")
    if not qdrant_client:
        return "❌ Error: El cliente de Qdrant no fue proporcionado para la operación RAG."

    print(f"📚 [RAG] Aprendiendo de archivos: {file_paths}")
    try:
        all_chunks_with_metadata = []
        processed_files_count = 0
        for file_path in file_paths:
            if not os.path.exists(file_path):
                print(f"⚠️ Archivo no encontrado, saltando: {file_path}")
                continue
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
            if not content.strip(): continue

            chunks = split_text_into_chunks(content)
            file_basename = os.path.basename(file_path)

            for i, chunk in enumerate(chunks):
                all_chunks_with_metadata.append({
                    'text_chunk': chunk,
                    'metadata': {'source': file_basename, 'file_path': file_path, 'chunk_index': i}
                })
            processed_files_count += 1

        if not all_chunks_with_metadata:
            return "❌ No se encontraron archivos válidos para procesar."

        batch_size = 100
        points_to_upsert = []

        for i in range(0, len(all_chunks_with_metadata), batch_size):
            batch = all_chunks_with_metadata[i:i + batch_size]
            batch_texts = [item['text_chunk'] for item in batch]

            batch_vectors = await asyncio.to_thread(embed_texts, batch_texts)

            for j, item in enumerate(batch):
                point_id = get_deterministic_id(item['metadata']['file_path'], item['metadata']['chunk_index'])
                points_to_upsert.append(
                    models.PointStruct(
                        id=point_id,
                        vector=batch_vectors[j],
                        payload={**item['metadata'], 'text': item['text_chunk']}
                    )
                )

        qdrant_client.upsert(collection_name=COLLECTION_NAME, points=points_to_upsert, wait=True)
        return f"✅ Aprendizaje completado: {len(points_to_upsert)} chunks de {processed_files_count} archivo(s) guardados."

    except Exception as e:
        return f"❌ Error en learn_from_files: {e}\n{traceback.format_exc()}"


async def learn_from_pdf(
        file_path: str, **kwargs
) -> str:
    """
    Extrae el texto de un único archivo PDF y lo memoriza en la base de conocimientos.
    """
    qdrant_client = kwargs.get("qdrant_client")
    if not qdrant_client:
        return "❌ Error: El cliente de Qdrant no fue proporcionado para la operación RAG."

    print(f"📖 [RAG] Iniciando lectura del PDF: {file_path}")
    if not file_path.lower().endswith(".pdf"):
        return f"❌ Error: La función 'learn_from_pdf' solo acepta archivos .pdf. Recibido: {file_path}"

    try:
        doc = fitz.open(file_path)
        full_text = ""
        for page_num, page in enumerate(doc):
            full_text += page.get_text()
            full_text += f"\n\n--- Fin de Página {page_num + 1} ---\n\n"
        doc.close()

        if not full_text.strip():
            return f"⚠️  El PDF '{os.path.basename(file_path)}' parece estar vacío."

        print(f"✅ Texto extraído de '{file_path}'. Procediendo a memorizar...")
        source_name = f"Contenido del PDF '{os.path.basename(file_path)}'"

        # Reutilizamos la lógica de learn_from_text aquí directamente para ser autocontenido
        return await learn_from_text(
            text_content=full_text,
            source_name=source_name,
            qdrant_client=qdrant_client
        )
    except Exception as e:
        return f"❌ Error catastrófico al procesar el PDF '{file_path}': {e}\n{traceback.format_exc()}"


async def learn_from_text(
        text_content: str, source_name: str = "direct_input", **kwargs
) -> str:
    """
    Aprende de un bloque de texto, lo procesa y lo guarda en la base de datos vectorial.
    """
    qdrant_client = kwargs.get("qdrant_client")
    if not qdrant_client:
        return "❌ Error: El cliente de Qdrant no fue proporcionado para la operación RAG."

    if not text_content.strip():
        return "❌ El texto proporcionado está vacío."

    print(f"📝 [RAG] Aprendiendo de texto directo (fuente: {source_name})")
    try:
        chunks = split_text_into_chunks(text_content)
        all_points = []
        BATCH_SIZE = 100

        for i in range(0, len(chunks), BATCH_SIZE):
            batch_chunks = chunks[i: i + BATCH_SIZE]

            batch_vectors = await asyncio.to_thread(embed_texts, batch_chunks)

            for j, (chunk, vector) in enumerate(zip(batch_chunks, batch_vectors)):
                point_id = get_deterministic_id(source_name, i + j)
                payload = {'source': source_name, 'text': chunk, 'chunk_index': i + j}
                all_points.append(models.PointStruct(id=point_id, vector=vector, payload=payload))

        qdrant_client.upsert(collection_name=COLLECTION_NAME, points=all_points, wait=True)
        return f"✅ Texto aprendido: {len(chunks)} chunks de '{source_name}' guardados exitosamente."

    except Exception as e:
        return f"❌ Error en learn_from_text: {e}\n{traceback.format_exc()}"


async def query_knowledge_base(
        query: str, top_k: int = 5, source_filter: Optional[str] = None, **kwargs
) -> str:
    """
    Busca en la base de conocimientos vectorial para encontrar información relevante a una consulta.
    """
    qdrant_client = kwargs.get("qdrant_client")
    if not qdrant_client:
        return "❌ Error: El cliente de Qdrant no fue proporcionado para la operación RAG."

    print(f"🔍 [RAG] Buscando. Query: '{query}', Filtro: '{source_filter}'")
    try:
        query_embedding = (await asyncio.to_thread(embed_texts, [query]))[0]

        filter_conditions = []
        if source_filter:
            filter_conditions.append(
                models.FieldCondition(key="source", match=models.MatchText(text=source_filter))
            )

        search_result = qdrant_client.search(
            collection_name=COLLECTION_NAME,
            query_vector=query_embedding,
            limit=top_k,
            query_filter=models.Filter(must=filter_conditions) if filter_conditions else None,
            with_payload=True
        )

        if not search_result:
            return "ℹ️ No se encontró información relevante para esa consulta en la base de conocimientos."

        context = "ℹ️ Información encontrada:\n\n==================================================\n"
        for hit in search_result:
            source = hit.payload.get('source', 'Desconocida')
            text = hit.payload.get('text', 'Contenido no disponible')
            relevance = hit.score
            context += f"📄 Fuente: {source} (Relevancia: {relevance:.4f})\n{text}\n\n--------------------------------------------------\n"

        return context.strip()
    except Exception as e:
        return f"❌ Error en query_knowledge_base: {e}\n{traceback.format_exc()}"


# --- BLOQUE DE PRUEBA UNITARIA (Adaptado) ---
if __name__ == "__main__":
    from dotenv import load_dotenv

    print("--- INICIANDO PRUEBA UNITARIA DEL MÓDULO RAG_MISTRAL (MODO ADAPTADO) ---")


    async def run_test():
        load_dotenv()
        test_qdrant_client = QdrantClient(location=":memory:")
        try:
            test_qdrant_client.recreate_collection(
                collection_name=COLLECTION_NAME,
                vectors_config=models.VectorParams(size=get_embedding_dim(), distance=models.Distance.COSINE)
            )
        except Exception as e:
            print(f"No se pudo recrear la colección, puede que ya exista. Error: {e}")

        test_file_path = "test_document.txt"
        with open(test_file_path, "w") as f:
            f.write("La IA es una disciplina fascinante. Mistral es un LLM.")
        print(f"\n[PASO 1] Archivo de prueba creado: {test_file_path}")

        clients = {"qdrant_client": test_qdrant_client}

        print("\n[PASO 2] Probando learn_from_files...")
        learn_file_result = await learn_from_files([test_file_path], **clients)
        print(f"-> Resultado: {learn_file_result}")
        assert "Error" not in learn_file_result

        test_text = "La clave secreta del proyecto es 'unicornio azul'."
        print("\n[PASO 3] Probando learn_from_text...")
        learn_text_result = await learn_from_text(test_text, source_name="test_direct_text", **clients)
        print(f"-> Resultado: {learn_text_result}")
        assert "Error" not in learn_text_result

        print("\n[PASO 4] Probando query_knowledge_base...")
        query = "¿Cuál es la clave secreta?"
        query_result = await query_knowledge_base(query, **clients)
        print(f"-> Resultado para la consulta '{query}':\n{query_result}")
        assert "unicornio azul" in query_result

        os.remove(test_file_path)
        print("\n[PASO 5] Archivo de prueba eliminado.")
        print("\n--- PRUEBA UNITARIA COMPLETADA CON ÉXITO ---")


    try:
        asyncio.run(run_test())
    except Exception as e:
        print(f"\n--- LA PRUEBA UNITARIA FALLÓ ---")
        print(f"Error: {e}")
        traceback.print_exc()
