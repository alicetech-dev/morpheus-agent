# local_embeddings.py
"""
Embeddings locales para Morpheus (reemplazo de `mistral-embed`).

Usa sentence-transformers. El modelo se carga una sola vez (singleton perezoso)
y la dimensión del vector se deriva automáticamente del modelo activo, de modo
que cambiar de modelo no requiere tocar el resto del código.

Modelo configurable con la variable de entorno MORPHEUS_EMBEDDING_MODEL.
  - Por defecto: "BAAI/bge-m3"  -> multilingüe, 1024 dims, sin prefijos query/passage
                                   (descarga ~2.2 GB la primera vez).
  - Alternativa liviana: "paraphrase-multilingual-MiniLM-L12-v2" -> 384 dims, ~470 MB.
"""

import os
import threading
from typing import List, Union
from dotenv import load_dotenv

# Este modulo lee su config de entorno al importarse, lo cual puede pasar
# antes de que morpheus_core.py llame a load_dotenv() (segun el orden de
# imports). Lo llamamos aca tambien para no depender de ese orden.
load_dotenv()

MODEL_NAME = os.getenv("MORPHEUS_EMBEDDING_MODEL", "BAAI/bge-m3")

_model = None
_lock = threading.Lock()


def _get_model():
    """Carga el modelo una sola vez, de forma segura entre hilos."""
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from sentence_transformers import SentenceTransformer
                print(f"🧠 [EMBEDDINGS] Cargando modelo local '{MODEL_NAME}' "
                      f"(puede tardar la primera vez)...")
                _model = SentenceTransformer(MODEL_NAME)
                print(f"✅ [EMBEDDINGS] Modelo listo (dim={_model_dim(_model)}).")
    return _model


def _model_dim(model) -> int:
    # sentence-transformers 6.x renombró get_sentence_embedding_dimension -> get_embedding_dimension
    getter = getattr(model, "get_embedding_dimension", None) or model.get_sentence_embedding_dimension
    return int(getter())


def get_embedding_dim() -> int:
    """Dimensión de los vectores del modelo activo (para crear la colección Qdrant)."""
    return _model_dim(_get_model())


def embed_texts(texts: Union[str, List[str]]) -> List[List[float]]:
    """
    Devuelve una lista de vectores (normalizados L2, aptos para distancia coseno).

    Es una llamada BLOQUEANTE (CPU/GPU). Desde código async, invocar con
    `await asyncio.to_thread(embed_texts, ...)` para no bloquear el event loop.
    """
    if isinstance(texts, str):
        texts = [texts]
    texts = [t if isinstance(t, str) else str(t) for t in texts]
    if not texts:
        return []
    model = _get_model()
    vectors = model.encode(
        texts,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
    return [v.tolist() for v in vectors]
