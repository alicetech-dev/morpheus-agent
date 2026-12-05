# wiki_search_tool.py
"""
Busqueda en Wikipedia para `!morpheus search <tema>`. Version simplificada,
busca el tema,
trae el resumen del mejor resultado y una imagen si hay.

Nota: se probo optimizar esto a una sola llamada con generator=search +
prop=extracts, pero la API de MediaWiki limita el extracto completo a UNA
sola pagina por pedido ("exlimit was too large") y no garantiza que sea la
del resultado mas relevante -- asi que quedan las 2-3 llamadas por separado
(busqueda, extracto del titulo elegido, imagen).

Ademas, reusar la MISMA sesion de aiohttp para esas 2-3 llamadas hacia que
la segunda casi siempre volviera 429: Wikimedia manda una cookie
"WMF-Last-Access" en la primera respuesta, y reenviarla en el siguiente
pedido (comportamiento normal de una sesion con cookie jar) dispara el
rechazo en el borde de su CDN. Se soluciona con cookie_jar=DummyCookieJar()
para no guardar/reenviar esa cookie entre pedidos.
"""
import asyncio
import os
import re

import aiohttp

WIKI_LANG = os.getenv("WIKI_LANG", "es")
WIKI_SEARCH_URL = f"https://{WIKI_LANG}.wikipedia.org/w/api.php"
WIKI_HEADERS = {"User-Agent": "Morpheus-Discord-Bot/1.0 "}
WIKI_SEARCH_MAX_CHARS = 1200
WIKI_MAX_RETRIES = 3

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_snippet(snippet: str) -> str:
    texto = _HTML_TAG_RE.sub("", snippet or "")
    return texto.replace("&quot;", '"').replace("&amp;", "&").strip()


async def _get_json(session: aiohttp.ClientSession, params: dict) -> dict | None:
    """GET con reintento/backoff si Wikimedia responde 429 (rate limit)."""
    for attempt in range(WIKI_MAX_RETRIES):
        async with session.get(WIKI_SEARCH_URL, params=params, headers=WIKI_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status == 429:
                await asyncio.sleep(2.0 * (attempt + 1))
                continue
            if resp.status != 200:
                return None
            return await resp.json()
    return None


async def _fetch_alternatives(session: aiohttp.ClientSession, topic: str) -> list[dict]:
    params = {"action": "query", "list": "search", "srsearch": topic, "srlimit": 6, "format": "json"}
    data = await _get_json(session, params)
    if not data:
        return []
    results = data.get("query", {}).get("search", [])
    return [
        {"title": r.get("title", ""), "snippet": _clean_snippet(r.get("snippet", ""))}
        for r in results if r.get("title")
    ]


async def _fetch_extract(session: aiohttp.ClientSession, titulo: str) -> str | None:
    params = {"action": "query", "prop": "extracts", "explaintext": 1, "titles": titulo, "format": "json"}
    data = await _get_json(session, params)
    if not data:
        return None
    pages = data.get("query", {}).get("pages", {})
    for page in pages.values():
        extracto = (page.get("extract") or "").strip()
        if extracto:
            return extracto
    return None


async def _fetch_image(session: aiohttp.ClientSession, titulo: str) -> str | None:
    params = {"action": "query", "prop": "pageimages", "piprop": "original", "titles": titulo, "format": "json"}
    data = await _get_json(session, params)
    if not data:
        return None
    pages = data.get("query", {}).get("pages", {})
    for page in pages.values():
        original = page.get("original")
        if original and original.get("source"):
            return original["source"]
    return None


async def search_wikipedia(topic: str) -> dict | None:
    """
    Busca un tema en Wikipedia. Devuelve {"title", "extract", "image_url",
    "alternatives"} o None si no encontro nada.
    """
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        alternativas = await _fetch_alternatives(session, topic)
        if not alternativas:
            return None

        topic_normalizado = topic.strip('"\' ').lower()
        top = next(
            (a for a in alternativas if a["title"].strip().lower() == topic_normalizado),
            alternativas[0],
        )
        extracto = await _fetch_extract(session, top["title"])
        if not extracto or len(extracto) < 50:
            return None
        imagen_url = await _fetch_image(session, top["title"])

    if len(extracto) > WIKI_SEARCH_MAX_CHARS:
        extracto = extracto[:WIKI_SEARCH_MAX_CHARS].rsplit(" ", 1)[0] + "..."

    return {
        "title": top["title"],
        "extract": extracto,
        "image_url": imagen_url,
        "alternatives": [a["title"] for a in alternativas if a["title"] != top["title"]][:5],
    }
