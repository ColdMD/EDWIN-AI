"""Keyless live internet search, public webpage reading, weather, math, and local Q&A.

Provides real web answers and spoken summaries even when no Gemini API key is configured.
All outbound HTTP fetches enforce public-IP SSRF checks.
"""
from __future__ import annotations

import ast
import datetime as dt
import email.utils
import html
import math
import operator
import re
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests
from bs4 import BeautifulSoup

from .actions import do_action, validate_url, BrowserSession

UA_BROWSER = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0'
)
UA_BOT = 'EDWIN-Windows-Assistant/3.0 (local-desktop)'

CREATOR_REPLY = 'I was created and developed by KS Muhammad.'

_HTTP_BROWSER = requests.Session()
_HTTP_BROWSER.headers.update({
    'User-Agent': UA_BROWSER,
    'Accept-Language': 'en-US,en;q=0.9',
})
_HTTP_BOT = requests.Session()
_HTTP_BOT.headers.update({'User-Agent': UA_BOT})

_CACHE_LOCK = threading.Lock()
_QUERY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL = 120.0

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_MATH_FUNCS = {
    'abs': abs,
    'round': round,
    'sqrt': math.sqrt,
    'sin': math.sin,
    'cos': math.cos,
    'tan': math.tan,
    'log': math.log,
    'log10': math.log10,
    'ceil': math.ceil,
    'floor': math.floor,
}
_MATH_CONSTS = {'pi': math.pi, 'e': math.e}

_WEATHER_CODES = {
    0: 'clear sky',
    1: 'mainly clear',
    2: 'partly cloudy',
    3: 'overcast',
    45: 'foggy',
    48: 'freezing fog',
    51: 'light drizzle',
    53: 'moderate drizzle',
    55: 'dense drizzle',
    61: 'light rain',
    63: 'moderate rain',
    65: 'heavy rain',
    71: 'light snow',
    73: 'moderate snow',
    75: 'heavy snow',
    80: 'rain showers',
    81: 'moderate rain showers',
    82: 'violent rain showers',
    95: 'thunderstorm',
    96: 'thunderstorm with hail',
    99: 'severe thunderstorm with hail',
}


def _strip_tags(raw: str) -> str:
    clean = re.sub(r'<[^>]+>', ' ', html.unescape(raw or ''))
    return ' '.join(clean.split())


def safe_math_eval(expr: str) -> float | int | None:
    """Safely evaluate basic arithmetic/scientific expressions via AST (no eval)."""
    cleaned = expr.strip().replace('^', '**').replace('×', '*').replace('÷', '/')
    if not cleaned or len(cleaned) > 120:
        return None
    if not re.fullmatch(r'[0-9a-zA-Z_+\-*/%.(),\s]+', cleaned):
        return None
    try:
        tree = ast.parse(cleaned, mode='eval')
    except SyntaxError:
        return None

    def _eval(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name) and node.id in _MATH_CONSTS:
            return _MATH_CONSTS[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(float(right)) > 1000:
                raise ValueError('Exponent too large')
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _MATH_FUNCS and not node.keywords:
            args = [_eval(a) for a in node.args]
            return _MATH_FUNCS[node.func.id](*args)
        raise ValueError('Unsupported expression')

    try:
        val = _eval(tree)
    except Exception:
        return None
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
    if isinstance(val, float) and val.is_integer():
        return int(val)
    if isinstance(val, float):
        return round(val, 6)
    return val


def _decode_ddg_url(href: str) -> str:
    raw = str(href or '').strip()
    if raw.startswith('//'):
        raw = 'https:' + raw
    if 'duckduckgo.com/l/' in raw and 'uddg=' in raw:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
        if qs.get('uddg'):
            return qs['uddg'][0]
    return raw


def _decode_bing_news_url(href: str) -> str:
    raw = str(href or '').strip()
    parsed = urllib.parse.urlsplit(raw)
    if parsed.hostname not in ('bing.com', 'www.bing.com') or parsed.path not in ('/news/apiclick', '/news/apiclick.aspx'):
        return raw
    target = urllib.parse.parse_qs(parsed.query).get('url', [])
    if target and urllib.parse.urlsplit(target[0]).scheme in ('http', 'https'):
        return target[0]
    return raw


def web_search(query: str, limit: int = 6) -> list[dict[str, str]]:
    """Fast live internet search without an API key via DuckDuckGo HTML POST with Bing RSS fallback."""
    clean = ' '.join(str(query or '').split())[:400]
    if not clean:
        raise ValueError('Search query required')
    limit = max(1, min(10, int(limit)))

    results: list[dict[str, str]] = []
    # Primary: DuckDuckGo HTML POST returns full-query exact results cleanly
    try:
        resp = _HTTP_BROWSER.post(
            'https://html.duckduckgo.com/html/',
            data={'q': clean},
            timeout=4.5,
        )
        if resp.ok and resp.status_code == 200:
            soup = BeautifulSoup(resp.text, 'html.parser')
            for item in soup.select('.result'):
                title_el = item.select_one('.result__a')
                snip_el = item.select_one('.result__snippet')
                if not title_el:
                    continue
                href = _decode_ddg_url(str(title_el.get('href', '')))
                title = title_el.get_text(' ', strip=True)
                snip = snip_el.get_text(' ', strip=True) if snip_el else ''
                if title and href.startswith(('http://', 'https://')) and 'duckduckgo.com/y.js' not in href:
                    results.append({'title': title, 'url': href, 'snippet': snip})
                if len(results) >= limit:
                    break
    except Exception:
        results = []

    if results:
        return results

    # Secondary fallback: Bing RSS
    try:
        resp = _HTTP_BROWSER.get(
            'https://www.bing.com/search',
            params={'q': clean, 'format': 'rss', 'mkt': 'en-US'},
            timeout=4.5,
        )
        if resp.ok and resp.text.lstrip().startswith('<'):
            root = ET.fromstring(resp.text)
            for item in root.findall('.//item'):
                title = _strip_tags(item.findtext('title') or '')
                link = (item.findtext('link') or '').strip()
                desc = _strip_tags(item.findtext('description') or '')
                if title and link.startswith(('http://', 'https://')):
                    results.append({'title': title, 'url': link, 'snippet': desc})
                if len(results) >= limit:
                    break
    except Exception:
        pass
    return results


def wikipedia_lookup(topic: str) -> dict[str, str] | None:
    """Look up a concise factual summary and canonical URL on English Wikipedia."""
    clean = ' '.join(str(topic or '').split())[:200]
    if not clean:
        return None
    try:
        search = _HTTP_BOT.get(
            'https://en.wikipedia.org/w/api.php',
            params={
                'action': 'query',
                'list': 'search',
                'srsearch': clean,
                'format': 'json',
                'utf8': 1,
                'srlimit': 1,
            },
            timeout=4.0,
        )
        if not search.ok:
            return None
        hits = search.json().get('query', {}).get('search') or []
        if not hits:
            return None
        title = hits[0].get('title', '').strip()
        if not title:
            return None
        slug = urllib.parse.quote(title.replace(' ', '_'), safe='')
        summary = _HTTP_BOT.get(
            f'https://en.wikipedia.org/api/rest_v1/page/summary/{slug}',
            timeout=4.0,
        )
        if not summary.ok:
            return None
        data = summary.json()
        extract = (data.get('extract') or '').strip()
        if not extract or data.get('type') == 'disambiguation':
            return None
        page_url = (
            data.get('content_urls', {}).get('desktop', {}).get('page')
            or f'https://en.wikipedia.org/wiki/{slug}'
        )
        return {'title': data.get('title') or title, 'summary': extract, 'url': page_url}
    except Exception:
        return None


def weather_lookup(location: str) -> dict[str, Any] | None:
    """Fetch current weather for a city/place using Open-Meteo (no API key required)."""
    place = ' '.join(str(location or '').split())[:100]
    if not place:
        return None
    try:
        geo = requests.get(
            'https://geocoding-api.open-meteo.com/v1/search',
            params={'name': place, 'count': 1, 'language': 'en', 'format': 'json'},
            headers={'User-Agent': UA_BOT},
            timeout=8,
        )
        if not geo.ok:
            return None
        matches = geo.json().get('results') or []
        if not matches:
            return None
        hit = matches[0]
        lat, lon = hit['latitude'], hit['longitude']
        label = ', '.join(x for x in (hit.get('name'), hit.get('admin1'), hit.get('country')) if x)
        fc = requests.get(
            'https://api.open-meteo.com/v1/forecast',
            params={
                'latitude': lat,
                'longitude': lon,
                'current': 'temperature_2m,relative_humidity_2m,apparent_temperature,wind_speed_10m,weather_code',
                'timezone': 'auto',
            },
            headers={'User-Agent': UA_BOT},
            timeout=8,
        )
        if not fc.ok:
            return None
        cur = fc.json().get('current') or {}
        if 'temperature_2m' not in cur:
            return None
        cond = _WEATHER_CODES.get(int(cur.get('weather_code', -1)), 'current conditions')
        return {
            'location': label,
            'temp_c': cur.get('temperature_2m'),
            'feels_c': cur.get('apparent_temperature'),
            'humidity': cur.get('relative_humidity_2m'),
            'wind_kmh': cur.get('wind_speed_10m'),
            'condition': cond,
            'url': f'https://open-meteo.com/',
        }
    except Exception:
        return None


def _publication_datetime(value: str) -> dt.datetime | None:
    raw = str(value or '').strip()
    if not raw:
        return None
    try:
        parsed = dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def news_search(query: str, limit: int = 6) -> list[dict[str, str]]:
    """Fetch dated publisher links from Bing News RSS for current-events questions."""
    clean = ' '.join(str(query or '').split())[:400]
    if not clean:
        raise ValueError('Search query required')
    limit = max(1, min(10, int(limit)))
    try:
        response = _HTTP_BROWSER.get(
            'https://www.bing.com/news/search',
            params={'q': clean, 'format': 'rss', 'mkt': 'en-US'},
            timeout=6,
        )
        if not response.ok:
            return []
        root = ET.fromstring(response.text)
    except (requests.RequestException, ET.ParseError, ValueError):
        return []

    results: list[dict[str, str]] = []
    for item in root.findall('.//item'):
        title = _strip_tags(item.findtext('title') or '')
        url = _decode_bing_news_url(item.findtext('link') or '')
        snippet = _strip_tags(item.findtext('description') or '')
        published = _publication_datetime(item.findtext('pubDate') or '')
        if not title or not url.startswith(('http://', 'https://')) or not published:
            continue
        results.append({
            'title': title,
            'url': url,
            'snippet': snippet,
            'published_at': published.isoformat(),
        })
        if len(results) >= limit:
            break
    return results


def _clean_sentences(text: str, max_sentences: int = 3, max_chars: int = 520) -> str:
    sentences = re.split(r'(?<=[.!?])\s+', ' '.join(text.split()))
    chosen: list[str] = []
    total = 0
    for s in sentences:
        if not s:
            continue
        if chosen and total + len(s) + 1 > max_chars:
            break
        chosen.append(s)
        total += len(s) + 1
        if len(chosen) >= max_sentences:
            break
    out = ' '.join(chosen).strip()
    return out[:max_chars] if out else text[:max_chars]


def _extract_search_topic(query: str) -> tuple[str, str, bool]:
    """Return (web_query, wiki_topic, is_encyclopedic_question)."""
    q = ' '.join(query.strip().split())
    q = re.sub(
        r'^(?:(?:can|could|would) you (?:please )?(?:give me|tell me|show me|find|search for|look up|share|provide)\s+|'
        r'(?:please\s+)?(?:give me|tell me|show me|find me|look up|search for|share|provide)\s+)',
        '',
        q,
        flags=re.I,
    )
    q = re.sub(r'^(?:what(?:\'s| is| are| was| were) (?:the )?|do you know (?:the )?)', '', q, flags=re.I)
    q = re.sub(r'\s+(?:going on|happening right now|happening these days|going on right now)[?.!]*$', '', q, flags=re.I)
    q = re.sub(r'^(?:the|a|an)\s+', '', q, flags=re.I)
    q = ' '.join(q.strip(' ?.!').split())
    is_live_news = bool(re.search(
        r'\b(?:latest|news|headlines|today|current|live|recent|yesterday|breaking|score|price|stock|update|updates|right now|going on|this week|this month)\b',
        q,
        re.I,
    ))
    encyclopedic = (not is_live_news) and bool(re.match(
        r'^(?:who|what|where|when|why|how)\s+(?:is|are|was|were|does|did|do)\b|^(?:tell me about|explain|define|summary of)\b',
        q,
        re.I,
    ))
    web_q = re.sub(
        r'^(?:please\s+)?(?:search(?:\s+the\s+web|\s+the\s+internet)?\s+for|google|look\s+up|find\s+out\s+about|find\s+info(?:rmation)?\s+on)\s+',
        '',
        q,
        flags=re.I,
    ).strip(' ?.!') or q.strip(' ?.!').strip()
    wiki_topic = re.sub(
        r'^(?:who|what|where|when)\s+(?:is|are|was|were)\s+(?:the\s+|a\s+|an\s+)?|^(?:tell me about|explain|define|summary of)\s+(?:the\s+)?',
        '',
        web_q,
        flags=re.I,
    ).strip(' ?.!') or web_q
    return web_q, wiki_topic, encyclopedic


_QUERY_STOP_WORDS = {
    'latest', 'news', 'headline', 'headlines', 'today', 'current', 'live', 'recent',
    'update', 'updates', 'going', 'happening', 'now', 'please', 'about', 'what',
    'when', 'where', 'who', 'why', 'how', 'the', 'a', 'an', 'is', 'are', 'was',
    'were', 'for', 'with', 'from', 'into', 'and', 'or', 'on', 'in', 'of', 'to',
    'can', 'you', 'me', 'give', 'tell', 'show', 'share', 'provide',
}


def _relevant_results(query: str, results: list[dict[str, str]]) -> list[dict[str, str]]:
    terms = {
        word for word in re.findall(r'[a-z0-9]+', query.lower())
        if len(word) > 1 and word not in _QUERY_STOP_WORDS
    }
    if not terms:
        return results
    ranked: list[tuple[int, int, dict[str, str]]] = []
    for index, result in enumerate(results):
        text = (result.get('title', '') + ' ' + result.get('snippet', '')).lower()
        score = sum(1 for term in terms if term in text)
        if score:
            ranked.append((score, -index, result))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [result for _, _, result in ranked]


def _verified_recent_news(results: list[dict[str, str]], days: int = 30) -> list[dict[str, str]]:
    """Keep only dated recent articles and prefer publication dates read from the publisher page."""
    recent: list[dict[str, str]] = []
    now = dt.datetime.now(dt.timezone.utc)
    candidates = []
    for item in results[:4]:
        feed_date = _publication_datetime(item.get('published_at', ''))
        if not feed_date or (now - feed_date).days > days or feed_date > now + dt.timedelta(days=1):
            continue
        candidates.append((item, feed_date))

    def publisher_date(item: dict[str, str]) -> dt.datetime | None:
        try:
            article = do_action('read_webpage', {'url': item['url']}, BrowserSession())
            return _publication_datetime(article.get('published_at', ''))
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = [pool.submit(publisher_date, item) for item, _ in candidates]
        for (item, feed_date), future in zip(candidates, checked):
            try:
                verified_date = future.result(timeout=14)
            except Exception:
                verified_date = None
            if verified_date:
                if (now - verified_date).days > days or verified_date > now + dt.timedelta(days=1):
                    continue
                item = {**item, 'published_at': verified_date.date().isoformat(), 'date_verified': 'publisher'}
            else:
                item = {**item, 'published_at': feed_date.date().isoformat(), 'date_verified': 'news-index'}
            recent.append(item)
    return recent


def _resolve_followup(query: str, history: list[dict[str, str]] | None) -> str:
    """Expand short pronoun follow-ups using the last user topic when available."""
    if not history:
        return query
    last_topic = ''
    for turn in reversed(history[-6:]):
        if turn.get('role') == 'user' and turn.get('text'):
            t = str(turn['text']).strip()
            if len(t.split()) >= 2 and not re.match(r'^(?:tell me more|more|explain more|why|how|what about)\b', t, re.I):
                last_topic = t
                break
    if not last_topic:
        return query
    if re.fullmatch(r'(?:tell me more|more details|elaborate|continue|go on)[.!?]*', query, re.I):
        return f'{last_topic} details overview'
    m_wa = re.match(r'^what about (?:in )?(.+?)[?.!]*$', query, re.I)
    if m_wa and re.search(r'\b(weather|temperature|forecast|time)\b', last_topic, re.I):
        return f'weather in {m_wa.group(1).strip()}'
    if re.search(r'\b(he|she|it|they|him|her|them|his|its|their)\b', query, re.I) and len(query.split()) <= 8:
        clean_topic, wiki_t, _ = _extract_search_topic(last_topic)
        subject = wiki_t or clean_topic
        return f'{query} ({subject})'
    return query


def _is_ollama_up() -> bool:
    try:
        with socket.create_connection(('127.0.0.1', 11434), timeout=0.05):
            return True
    except OSError:
        return False


def _ollama_chat(query: str, history: list[dict[str, str]] | None = None, context: str = '') -> str | None:
    """Use local Ollama (127.0.0.1:11434) automatically if running; returns None instantly if not."""
    if not _is_ollama_up():
        return None
    try:
        tags = requests.get('http://127.0.0.1:11434/api/tags', timeout=0.5)
        if not tags.ok:
            return None
        models = [m.get('name') for m in (tags.json().get('models') or []) if m.get('name')]
        if not models:
            return None
        model = next((m for m in models if not re.search(r'embed', m, re.I)), models[0])
        sys_msg = (
            'You are EDWIN, a clear, concise Windows AI assistant. '
            'If asked who created and developed you, answer exactly: I was created and developed by KS Muhammad. '
            'Keep answers clear, exact, and natural to speak aloud. '
            'When using reference context, do not add facts that are not supported by it.'
        )
        if context:
            sys_msg += '\n\nReference context:\n' + context[:2500]
        messages = [{'role': 'system', 'content': sys_msg}]
        for turn in (history or [])[-6:]:
            role = 'assistant' if turn.get('role') == 'model' else 'user'
            txt = str(turn.get('text', '')).strip()
            if txt:
                messages.append({'role': role, 'content': txt[:1500]})
        messages.append({'role': 'user', 'content': query})
        resp = requests.post(
            'http://127.0.0.1:11434/api/chat',
            json={'model': model, 'messages': messages, 'stream': False},
            timeout=25,
        )
        if resp.ok:
            content = (resp.json().get('message') or {}).get('content', '').strip()
            return content[:4000] if content else None
    except Exception:
        return None
    return None


def answer_screen_query(
    question: str,
    screen_ctx: dict[str, Any],
    *,
    gemini_key: str = '',
    model: str = '',
) -> dict[str, Any]:
    """Answer a question about the current screen using Gemini Vision (if keyed), Ollama, or OCR/UIA."""
    q = ' '.join(str(question or '').strip().split()) or 'Describe what is currently on my screen and highlight anything important.'
    window = screen_ctx.get('window') or 'Desktop'
    ocr_text = (screen_ctx.get('text') or '').strip()
    controls = (screen_ctx.get('controls') or '').strip()
    image_b64 = screen_ctx.get('image_b64') or ''

    if gemini_key and image_b64:
        try:
            from .agent import _best_model
            chosen = model.strip()
            if not re.fullmatch(r'(?:models/)?gemini-[A-Za-z0-9._-]+', chosen):
                chosen = _best_model(gemini_key)
            if chosen.startswith('models/'):
                chosen = chosen[7:]
            prompt = (
                f'Active window: {window}\n'
                f'User request: {q}\n'
                + (f'OCR text excerpt:\n{ocr_text[:2500]}\n' if ocr_text else '')
                + 'Be concise, helpful, and natural to read aloud.'
            )
            payload = {
                'contents': [{
                    'role': 'user',
                    'parts': [
                        {'text': prompt},
                        {'inlineData': {'mimeType': 'image/png', 'data': image_b64}},
                    ],
                }],
                'generationConfig': {'temperature': 0.2, 'maxOutputTokens': 1024},
            }
            r = requests.post(
                f'https://generativelanguage.googleapis.com/v1beta/models/{chosen}:generateContent',
                headers={'x-goog-api-key': gemini_key, 'Content-Type': 'application/json'},
                json=payload,
                timeout=45,
            )
            if r.ok:
                parts = r.json().get('candidates', [{}])[0].get('content', {}).get('parts', [])
                reply = ''.join(p.get('text', '') for p in parts if isinstance(p.get('text'), str)).strip()
                if reply:
                    return {'reply': reply, 'window': window, 'text': ocr_text, 'mode': 'gemini_vision'}
        except Exception:
            pass

    # Keyless fallback: local Ollama (if running) or OCR + UIA structured summary
    ctx_blob = f'Window: {window}\nVisible UI controls: {controls[:700]}\nVisible screen text:\n{ocr_text[:2500]}'
    ollama = _ollama_chat(q, context=ctx_blob)
    if ollama:
        return {'reply': ollama, 'window': window, 'text': ocr_text, 'mode': 'ollama'}

    if not ocr_text and not controls:
        return {
            'reply': f'I inspected {window}, but could not detect readable text or UI controls.',
            'window': window,
            'text': '',
            'mode': 'ocr_empty',
        }
    lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
    preview = ' '.join(lines)[:380] if lines else controls[:320]
    return {
        'reply': f'On {window}, I can see: {preview}',
        'window': window,
        'text': ocr_text,
        'mode': 'ocr_local',
    }


def is_creator_question(query: str) -> bool:
    """Return True whenever the user asks who made, created, built, or designed EDWIN."""
    low = ' '.join(str(query or '').lower().split()).rstrip('?.! ')
    return bool(re.search(
        r'\bwho\s+(?:made|created|built|designed|programmed|developed|coded|invented|authored|owns)\s+(?:you|edwin)\b'
        r'|\bwho(?:\'s|\s+is)\s+(?:your|edwin\'?s?)\s+(?:creator|maker|developer|author|founder|designer|programmer|owner)\b'
        r'|\bwhose\s+(?:creation|assistant|ai)\s+(?:are\s+you|is\s+edwin)\b',
        low,
    ))


def _summarize_recent_news(query: str, results: list[dict[str, str]]) -> str:
    if not results:
        return ''
    lines: list[str] = []
    for item in results[:3]:
        summary = _clean_sentences(item.get('snippet', ''), max_sentences=1, max_chars=260)
        if not summary:
            continue
        source_date = item.get('published_at', '')
        date_note = f" ({source_date})" if source_date else ''
        if item.get('date_verified') == 'publisher':
            date_note += ' · publisher date confirmed'
        elif item.get('date_verified') == 'news-index':
            date_note += ' · news index date'
        lines.append(f"• {summary}{date_note}")
    if not lines:
        return ''
    subject = re.sub(r'\b(?:latest|news|headlines|today|current|recent|going on|happening right now)\b', '', query, flags=re.I)
    subject = ' '.join(subject.split()).strip(' ?.!') or 'the topic'
    return f'Recent developments for {subject}:\n' + '\n'.join(lines)


def _pick_best_answer(question: str, web_results: list[dict[str, str]], wiki: dict[str, str] | None) -> str:
    """Select the exact sentences that directly answer the user's question and strip citation noise."""
    stop = {'what', 'who', 'where', 'when', 'why', 'how', 'is', 'are', 'was', 'were', 'the', 'a', 'an', 'of', 'in', 'on', 'for', 'to', 'and', 'tell', 'me', 'about'}
    q_words = [w for w in re.findall(r'[a-z0-9]+', question.lower()) if w not in stop and len(w) > 1]
    needs_number = bool(re.search(r'\b(height|tall|high|long|far|distance|population|age|old|many|much|cost|price|year|when|born|died|elevation|depth|speed|area|size)\b', question, re.I))
    is_who = bool(re.match(r'^who\b', question.strip(), re.I))

    candidates: list[tuple[float, str]] = []
    seen: set[str] = set()

    def _add_text(blob: str, base_bonus: float) -> None:
        cleaned = re.sub(r'\[\d+\]|\[citation needed\]', '', blob or '')
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        for sent in re.split(r'(?<=[.!?])\s+', cleaned):
            s = sent.strip()
            if len(s) < 18 or s.lower() in seen:
                continue
            seen.add(s.lower())
            s_low = s.lower()
            overlap = sum(1 for w in q_words if w in s_low)
            score = base_bonus + overlap * 2.0
            if needs_number and re.search(r'\d', s):
                score += 2.5
            if is_who and re.search(r'\b[A-Z][a-z]+ [A-Z][a-z]+\b', s):
                score += 1.5
            if re.search(r'\b(is|was|are|equals|measures|located|capital)\b', s_low):
                score += 0.6
            candidates.append((score, s))

    for idx, item in enumerate(web_results[:4]):
        bonus = max(0.0, 2.0 - idx * 0.4)
        if item.get('snippet'):
            _add_text(item['snippet'], bonus)
    if wiki and wiki.get('summary'):
        _add_text(wiki['summary'], 1.4)

    if not candidates:
        return ''
    candidates.sort(key=lambda x: x[0], reverse=True)
    chosen: list[str] = []
    total = 0
    for _, s in candidates:
        if chosen and total + len(s) + 1 > 460:
            break
        chosen.append(s)
        total += len(s) + 1
        if len(chosen) >= 2:
            break
    return ' '.join(chosen)


def answer_without_key(
    query: str,
    memory_store: Any = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Answer chat, math, weather, system, URL, and live web search queries fast without an API key."""
    raw_q = ' '.join(str(query or '').strip().split())
    if not raw_q:
        return {'reply': 'I am ready. Ask me anything or give me a Windows command.', 'sources': [], 'query': ''}

    # 0. Permanent creator lock (never overridden)
    if is_creator_question(raw_q):
        return {'reply': CREATOR_REPLY, 'sources': [], 'query': ''}

    q = _resolve_followup(raw_q, history)
    low = q.lower().rstrip('?.!')

    # 1. Conversational greetings & identity
    if re.fullmatch(r'(?:hi|hello|hey|good morning|good afternoon|good evening)(?:\s+edwin)?', low):
        return {
            'reply': 'Hello. EDWIN is online with live internet search, screen vision, voice output, and Windows automation ready. How can I help?',
            'sources': [],
            'query': '',
        }
    if re.fullmatch(r'how are you(?:\s+doing)?', low):
        return {
            'reply': 'All local systems, screen vision, and internet search are online and ready at your command.',
            'sources': [],
            'query': '',
        }
    if re.fullmatch(r'(?:who are you|what are you|what is edwin|what can you do|help)', low):
        return {
            'reply': (
                'I am EDWIN. Even without a Gemini API key, I can answer questions using live internet search, '
                'check weather and system status, solve math, remember local notes, read and click elements on your screen, '
                'write prompts into ChatGPT or any app, play YouTube videos, and speak every response aloud.'
            ),
            'sources': [],
            'query': '',
        }

    # 2. Local date / time
    if re.fullmatch(r'(?:what(?:\'s| is)? (?:the )?)?(?:current )?(?:time|date|day)(?: today| right now)?', low):
        now = dt.datetime.now()
        return {
            'reply': f"It is {now.strftime('%I:%M %p').lstrip('0')} on {now.strftime('%A, %B %d, %Y')}.",
            'sources': [],
            'query': '',
        }

    # 3. Safe math
    math_candidate = re.sub(r'^(?:what is|calculate|compute|solve|eval(?:uate)?)\s+', '', q, flags=re.I).rstrip('? ')
    if re.search(r'\d', math_candidate) and re.search(r'[+\-*/^%()]|\bsqrt\b|\bsin\b|\bcos\b|\btan\b', math_candidate):
        val = safe_math_eval(math_candidate)
        if val is not None:
            return {'reply': f'{math_candidate} equals {val}.', 'sources': [], 'query': ''}

    # 4. System status
    if re.fullmatch(r'(?:check |show |what is my |how is my )?(?:system status|pc status|cpu usage|ram usage|memory usage|battery|disk space)', low):
        info = do_action('system_status', {}, BrowserSession())
        batt_note = f", Battery {info['battery_percent']}%" if info.get('battery_percent') is not None else ''
        return {
            'reply': (
                f"Your PC is at {info['cpu_percent']}% CPU and {info['memory_percent']}% RAM usage, "
                f"with {info['disk_free_gb']} GB free disk space{batt_note}."
            ),
            'sources': [],
            'query': '',
        }

    # 5. Saved local memory lookup
    mem_match = re.match(r'^(?:search (?:my |local )?memory for|what do you remember about)\s+(.+)', q, re.I)
    if mem_match and memory_store is not None:
        term = mem_match.group(1).strip(' ?.')
        hits = memory_store.search(term, limit=5)
        if hits:
            lines = '; '.join(h['content'] for h in hits[:3])
            return {'reply': f'From your local memory: {lines}', 'sources': [], 'query': ''}
        return {'reply': f'I found no saved local memory notes matching "{term}".', 'sources': [], 'query': ''}

    # 6. Direct public URL read / summarize
    url_match = re.search(r'(https?://[^\s<>"\']+)', q, re.I)
    if url_match:
        target_url = url_match.group(1).rstrip('.,)!?')
        try:
            validate_url(target_url, read=True)
            page = do_action('read_webpage', {'url': target_url}, BrowserSession())
            title = page.get('title') or target_url
            excerpt = _clean_sentences(page.get('text') or '', max_sentences=3, max_chars=520)
            reply = f'{title}: {excerpt}' if excerpt else f'Fetched {title}, but it had no readable article text.'
            return {
                'reply': reply,
                'sources': [{'title': title, 'uri': page.get('url') or target_url}],
                'query': target_url,
            }
        except Exception as exc:
            return {'reply': f'Could not read that webpage: {exc}', 'sources': [], 'query': target_url}

    # 7. Live weather (keyless Open-Meteo)
    w_match = re.match(
        r'^(?:what(?:\'s| is) the )?(?:current )?(?:weather|temperature|forecast)(?:\s+(?:like\s+)?(?:in|at|for))?\s+(.+?)(?:\s+today|\s+now)?[?.!]*$',
        q,
        re.I,
    )
    if w_match:
        city = w_match.group(1).strip()
        w = weather_lookup(city)
        if w:
            return {
                'reply': (
                    f"Weather in {w['location']}: {w['condition']}, {w['temp_c']}°C "
                    f"(feels like {w['feels_c']}°C), humidity {w['humidity']}%, wind {w['wind_kmh']} km/h."
                ),
                'sources': [{'title': f"Open-Meteo Weather · {w['location']}", 'uri': w['url']}],
                'query': f'weather {city}',
            }

    # 8. Search using the subject, not the conversational lead-in.
    topic, wiki_topic, encyclopedic = _extract_search_topic(q)
    cache_key = q.lower()
    with _CACHE_LOCK:
        cached = _QUERY_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < _CACHE_TTL:
            return dict(cached[1])

    is_news_request = bool(re.search(
        r'\b(?:news|headlines|going on|happening right now|recent developments|current developments|breaking news|yesterday|last night|this week|this month)\b|'
        r'\blatest\b(?!\s+(?:price|stock|score|weather|temperature|forecast))',
        topic,
        re.I,
    ))
    want_wiki = encyclopedic or (
        len(wiki_topic.split()) <= 3
        and not re.search(r'\b(?:latest|news|today|price|score|live|current|recent)\b', topic, re.I)
    )
    web_results: list[dict[str, str]] = []
    wiki: dict[str, str] | None = None

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_web = pool.submit(news_search if is_news_request else web_search, topic, 6)
        fut_wiki = pool.submit(wikipedia_lookup, wiki_topic) if want_wiki else None
        try:
            web_results = fut_web.result(timeout=6.0)
        except Exception:
            web_results = []
        if fut_wiki is not None:
            try:
                wiki = fut_wiki.result(timeout=5.0)
            except Exception:
                wiki = None

    web_results = _relevant_results(topic, web_results)
    if is_news_request:
        web_results = _verified_recent_news(web_results)

    sources: list[dict[str, str]] = []
    for item in web_results:
        if len(sources) >= 5:
            break
        if not any(s['uri'] == item['url'] for s in sources):
            source = {'title': item['title'], 'uri': item['url']}
            if item.get('published_at'):
                source['published_at'] = item['published_at']
                source['date_verified'] = item.get('date_verified', '')
            sources.append(source)
    if wiki and len(sources) < 5 and not any(s['uri'] == wiki['url'] for s in sources):
        sources.append({'title': f"Wikipedia · {wiki['title']}", 'uri': wiki['url']})

    if _is_ollama_up():
        mem_notes = ''
        if memory_store is not None:
            try:
                mem_hits = memory_store.search(topic, limit=3)
                if mem_hits:
                    mem_notes = 'Saved user notes: ' + '; '.join(m['content'] for m in mem_hits)
            except Exception:
                pass
        web_ctx = '\n'.join(filter(None, [
            mem_notes,
            f"Wikipedia: {wiki['summary']}" if wiki else '',
            '\n'.join(
                f"- {x['title']} ({x.get('published_at', 'date unavailable')}): {x['snippet']}"
                for x in web_results[:4]
            ),
        ]))
        ollama_ans = _ollama_chat(raw_q, history=history, context=web_ctx)
        if ollama_ans:
            res = {'reply': ollama_ans, 'sources': sources, 'query': topic}
            with _CACHE_LOCK:
                if len(_QUERY_CACHE) > 64:
                    _QUERY_CACHE.clear()
                _QUERY_CACHE[cache_key] = (time.monotonic(), res)
            return res

    if is_news_request:
        news_summary = _summarize_recent_news(topic, web_results)
        if news_summary:
            res = {'reply': news_summary, 'sources': sources, 'query': topic}
            with _CACHE_LOCK:
                if len(_QUERY_CACHE) > 64:
                    _QUERY_CACHE.clear()
                _QUERY_CACHE[cache_key] = (time.monotonic(), res)
            return res

    best_answer = _pick_best_answer(topic, web_results, wiki)
    if best_answer:
        res = {'reply': best_answer, 'sources': sources, 'query': topic}
        with _CACHE_LOCK:
            if len(_QUERY_CACHE) > 64:
                _QUERY_CACHE.clear()
            _QUERY_CACHE[cache_key] = (time.monotonic(), res)
        return res

    if wiki:
        summary = _clean_sentences(wiki['summary'], max_sentences=3, max_chars=480)
        res = {'reply': summary, 'sources': sources, 'query': topic}
        with _CACHE_LOCK:
            _QUERY_CACHE[cache_key] = (time.monotonic(), res)
        return res

    return {
        'reply': 'I could not reach live internet search right now. Check your network connection or try again in a moment.',
        'sources': [],
        'query': topic,
    }
