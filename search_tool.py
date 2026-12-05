# search_tool.py
import os
import httpx
import asyncio
from googleapiclient.discovery import build # Asegúrate de tener 'google-api-python-client' instalado
from exa_py import Exa # Asegúrate de tener 'exa-py' instalado
import logging

# Configuración básica de logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

async def search_google(query: str, api_key: str, search_engine_id: str, num_results: int = 3) -> list:
    """Realiza una búsqueda en Google Custom Search."""
    if not api_key or not search_engine_id:
        logger.warning("Google API Key or Search Engine ID is missing. Skipping Google search.")
        return []
    
    try:
        service = build("customsearch", "v1", developerKey=api_key)
        # Ajusta el nombre del parámetro según lo que acepta la API.
        # 'q' es el query, 'cx' es el search engine ID, 'num' es el número de resultados.
        res = service.cse().list(q=query, cx=search_engine_id, num=num_results).execute()
        
        results = []
        if 'items' in res:
            for item in res['items']:
                results.append({
                    'title': item.get('title'),
                    'url': item.get('link'),
                    'snippet': item.get('snippet') # Google usa 'snippet'
                })
        logger.info(f"   ✅ Google (PycURL) devolvió {len(results)} resultados.")
        return results
    except Exception as e:
        logger.error(f"   ❌ Google (PycURL) falló con: {e}")
        return []

async def search_exa(query: str, api_key: str, num_results: int = 3) -> list:
    """Realiza una búsqueda con Exa.AI."""
    if not api_key:
        logger.warning("Exa API Key is missing. Skipping Exa search.")
        return []
    
    try:
        exa = Exa(api_key=api_key)
        # Puedes ajustar los parámetros de búsqueda de Exa según necesites (por ejemplo, 'type', 'category', 'start_published_date')
        # Si quieres solo el resumen corto, usa 'summary=True'
        # Si quieres el contenido completo de la página, usa 'contents=True'
        response = exa.search(query=query, num_results=num_results) # Devuelve un objeto SearchResponse
        
        results = []
        # Exa devuelve los resultados en response.results
        for result in response.results:
            results.append({
                'title': result.title,
                'url': result.url,
                'snippet': result.text # <<< CAMBIO CRÍTICO AQUÍ: ASUMIMOS QUE EXA USA 'text' O 'summary' >>>
                                      # Si Exa devuelve un campo diferente para el resumen, ajústalo aquí (ej. result.summary)
            })
        logger.info(f"   ✅ Exa (SDK) devolvió {len(results)} resultados.")
        return results
    except Exception as e:
        logger.error(f"   ❌ Exa (SDK) falló con: {e}")
        return []

async def search_web_concurrent(query: str, num_results: int = 3, google_api_key: str = None, search_engine_id: str = None, exa_api_key: str = None) -> list:
    """Realiza búsquedas web concurrentes usando Google y Exa."""
    logger.info(f"🧠 [DEBUG] Iniciando búsqueda HÍBRIDA (Google+Exa) para: '{query}'")

    google_task = asyncio.create_task(search_google(query, google_api_key, search_engine_id, num_results))
    exa_task = asyncio.create_task(search_exa(query, exa_api_key, num_results))

    google_results, exa_results = await asyncio.gather(google_task, exa_task)

    unique_results = {}
    
    # Agregar resultados de Google
    for res in google_results:
        if res and res.get('url'): # Asegurarse de que el resultado no sea None y tenga una URL
            unique_results[res['url']] = {
                'title': res.get('title', 'No Title'),
                'url': res['url'],
                'snippet': res.get('snippet', 'No snippet available.') # Usar .get para evitar KeyError si falta
            }

    # Agregar resultados de Exa (priorizando Exa si hay duplicados, o viceversa)
    for res in exa_results:
        if res and res.get('url'): # Asegurarse de que el resultado no sea None y tenga una URL
            # Puedes decidir si Exa sobrescribe a Google si la URL es la misma.
            # Aquí, Exa sobrescribe si ya existe la URL, lo que le da prioridad a Exa.
            unique_results[res['url']] = {
                'title': res.get('title', 'No Title'),
                'url': res['url'],
                'snippet': res.get('snippet', 'No snippet available.') # Usar .get para evitar KeyError si falta
            }

    final_results = list(unique_results.values())
    logger.info(f"   ✨ Búsqueda finalizada. Total de {len(final_results)} resultados únicos agregados.")
    return final_results

if __name__ == '__main__':
    from dotenv import load_dotenv
    load_dotenv()

    # Configura tus claves aquí para la prueba local
    test_google_api_key = os.getenv("GOOGLE_API_KEY")
    test_search_engine_id = os.getenv("SEARCH_ENGINE_ID")
    test_exa_api_key = os.getenv("EXA_API_KEY")

    async def test_search():
        print("\n--- Testing search_web_concurrent ---")
        query = "best programming languages 2024"
        results = await search_web_concurrent(query, 
                                            google_api_key=test_google_api_key, 
                                            search_engine_id=test_search_engine_id, 
                                            exa_api_key=test_exa_api_key)
        
        if results:
            for i, r in enumerate(results):
                print(f"Result {i+1}:")
                print(f"  Title: {r.get('title', 'N/A')}")
                print(f"  URL: {r.get('url', 'N/A')}")
                print(f"  Snippet: {r.get('snippet', 'N/A')[:150]}...") # Limitar snippet para visualización
                print("-" * 20)
        else:
            print("No results found or search failed.")

    asyncio.run(test_search())
