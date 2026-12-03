"""Capa LLM: traducción, emoción textual y resumen clínico.

Soporta dos proveedores. Por defecto se elige solo segun que API key haya
configurada; LLM_PROVIDER lo fuerza:

    LLM_PROVIDER=claude   -> API de Anthropic (necesita ANTHROPIC_API_KEY)
    LLM_PROVIDER=gemini   -> Google Gemini (necesita GEMINI_API_KEY)

OJO: la suscripcion Claude Pro/Max no habilita la API. Son productos con
facturacion separada; la API se paga con creditos en console.anthropic.com.

La interfaz pública no cambia: `translate_and_tag()` y `clinical_summary()`.
El pipeline no sabe ni le importa qué proveedor está detrás.

Responsabilidad del LLM en este sistema: traducir e interpretar contenido.
NO mide ritmo, NO identifica hablantes, NO calcula fluidez — eso sale de la
señal (diarize.py / prosody.py). Un modelo de lenguaje no escucha el audio.
"""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from ..core.config import EMOTIONS

# Anthropic
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# Google
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
GEMINI_MODEL_BULK = os.getenv("GEMINI_MODEL_BULK", "gemini-flash-lite-latest")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


def _pick_provider() -> str:
    forced = os.getenv("LLM_PROVIDER", "").strip().lower()
    if forced in ("claude", "gemini"):
        return forced
    if ANTHROPIC_API_KEY:
        return "claude"
    if GEMINI_API_KEY:
        return "gemini"
    return "claude"


PROVIDER = _pick_provider()

# Con Gemini usamos chunks más grandes (menos requests) y paralelismo 1 para respetar el RPM
CHUNK_SIZE = int(os.getenv("LLM_CHUNK_SIZE", "60" if PROVIDER == "gemini" else "40"))
MAX_PARALLEL = int(os.getenv("LLM_MAX_PARALLEL", "1" if PROVIDER == "gemini" else "6"))

RIESGOS = ["Bajo", "Medio", "Alto"]

_EMO_LOOKUP = {e.lower(): e for e in EMOTIONS}


# ---------------------------------------------------------------------------
# Esquemas de salida
# ---------------------------------------------------------------------------

CHUNK_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "i": {"type": "integer"},
                    "en": {"type": "string"},
                    "emocion": {"type": "string", "enum": EMOTIONS},
                },
                "required": ["i", "en", "emocion"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "resumen": {"type": "string"},
        "riesgo": {"type": "string", "enum": RIESGOS},
        "justificacion_riesgo": {"type": "string"},
        "indicadores": {"type": "array", "items": {"type": "string"}},
        "sugerencias": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["resumen", "riesgo", "justificacion_riesgo",
                 "indicadores", "sugerencias"],
    "additionalProperties": False,
}


def is_configured() -> bool:
    return bool(ANTHROPIC_API_KEY if PROVIDER == "claude" else GEMINI_API_KEY)


_resolved: dict[str, str] = {}


def describe() -> dict:
    if PROVIDER == "claude":
        cfg = {"resumen": CLAUDE_MODEL, "traduccion": CLAUDE_MODEL}
    else:
        cfg = {"resumen": GEMINI_MODEL, "traduccion": GEMINI_MODEL_BULK}
    return {
        "proveedor": PROVIDER,
        "configurado": is_configured(),
        "modelos": cfg,
        "version_resuelta": dict(_resolved),
        "chunk_size": CHUNK_SIZE,
        "paralelismo": MAX_PARALLEL,
    }


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SYSTEM_TRANSLATE = (
    "Sos un traductor profesional especializado en material clínico. "
    "Traducís transcripciones de sesiones de psicoterapia en español rioplatense "
    "al inglés, de forma fiel y natural, preservando el registro coloquial y las "
    "vacilaciones propias del habla espontánea. También clasificás la emoción "
    "predominante del texto."
)

SYSTEM_SUMMARY = (
    "Sos un psicólogo clínico que redacta notas de sesión. Escribís SIEMPRE en "
    "español rioplatense, con lenguaje técnico pero legible. Te apoyás tanto en el "
    "contenido de la sesión como en las métricas acústicas objetivas que se te dan."
)


def _chunk_prompt(items):
    lines = "\n".join(
        "{}. [{}] {}".format(i, it["speaker_label"], it["text"])
        for i, it in enumerate(items)
    )
    n = len(items)
    emociones = ", ".join(EMOTIONS)
    return f"""Procesá estos {n} enunciados de una sesión de psicoterapia.

Para CADA enunciado devolvé:
- "i": el índice exacto que te di (no lo cambies).
- "en": traducción fiel al inglés, natural y no literal.
- "emocion": UNA etiqueta de la lista permitida.

Devolvé exactamente {n} objetos, uno por enunciado. No agregues ni omitas.

ENUNCIADOS:
{lines}

Respondé SOLO con este JSON, sin texto alrededor:
{{"items": [{{"i": 0, "en": "...", "emocion": "..."}}]}}

"emocion" debe ser exactamente una de: {emociones}"""


def _summary_prompt(segments, stats):
    transcript = "\n".join(
        "[{:.0f}s] {}: {}".format(s["start"], s.get("role", "?"), s["text"])
        for s in segments
    )[:120000]
    metrics_txt = json.dumps(stats, ensure_ascii=False, indent=1)

    return f"""Analizá esta sesión de psicoterapia y redactá la nota clínica.

MÉTRICAS ACÚSTICAS OBJETIVAS (medidas sobre la señal, no estimadas):
{metrics_txt}

Cómo interpretarlas: en español rioplatense la velocidad normal va de 5 a 7
sílabas/s. `talk_share` es el porcentaje del tiempo total de habla.

IMPORTANTE con las métricas: no describas un valor como alto, bajo, elevado ni
acelerado si cae dentro del rango normal. Si está dentro del rango, o no lo
menciones o decí que es normal. Inventar una alteración que los números no
muestran arruina el informe.

TRANSCRIPCIÓN:
{transcript}

Devolvé:
- "resumen": 120-180 palabras, en lenguaje llano y directo. Qué trajo la
  persona, cómo se la vio, qué dificultades aparecieron. Evitá jerga.
- "riesgo": nivel de riesgo clínico global.
- "justificacion_riesgo": 1-2 frases explicando por qué asignaste ese nivel.
- "indicadores": 3 observaciones concretas y en lenguaje simple, citando el
  segundo cuando corresponda.
- "sugerencias": 2 a 4 líneas de trabajo para próximas sesiones.

TODO en español."""


# ---------------------------------------------------------------------------
# Backend: Anthropic
# ---------------------------------------------------------------------------

_client = None


def _anthropic():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


def _claude_json(system, prompt, schema, effort):
    resp = _anthropic().beta.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": prompt}],
        output_config={
            "format": {"type": "json_schema", "schema": schema},
            "effort": effort,
        },
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )

    if resp.stop_reason == "refusal":
        detail = getattr(resp, "stop_details", None)
        cat = getattr(detail, "category", None) if detail else None
        raise RuntimeError(
            "El modelo rechazó el contenido"
            + (" (categoría: {})".format(cat) if cat else "")
        )

    _resolved[CLAUDE_MODEL] = getattr(resp, "model", CLAUDE_MODEL)

    text = next((b.text for b in resp.content if b.type == "text"), None)
    if not text:
        raise RuntimeError("Respuesta sin contenido de texto")
    return json.loads(text)


# ---------------------------------------------------------------------------
# Backend: Gemini (Thread-safe y tolerante a cierres)
# ---------------------------------------------------------------------------

_SAFETY_CATEGORIES = (
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
)

_thread_local = threading.local()


def _google():
    """Retorna un cliente independiente por cada hilo del pool."""
    client = getattr(_thread_local, "client", None)
    if client is None:
        from google import genai
        from google.genai import types
        # Las versiones nuevas del SDK usan la API v1 por defecto, y ahí no
        # existen los alias "gemini-flash-latest" / "gemini-flash-lite-latest"
        # (404 NOT_FOUND). Fijamos v1beta para que funcione con cualquier SDK.
        client = genai.Client(api_key=GEMINI_API_KEY,
                              http_options=types.HttpOptions(api_version="v1beta"))
        _thread_local.client = client
    return client


def _reset_google():
    """Descarta el cliente cerrado del hilo actual para forzar uno nuevo."""
    _thread_local.client = None


def _gemini_json(system, prompt, schema, effort, model_name=None):
    from google.genai import types

    alias = model_name or GEMINI_MODEL
    try:
        resp = _google().models.generate_content(
            model=alias,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=0.15,
                response_mime_type="application/json",
                safety_settings=[
                    types.SafetySetting(category=c, threshold="BLOCK_NONE")
                    for c in _SAFETY_CATEGORIES
                ],
                http_options=types.HttpOptions(timeout=180_000),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
    except RuntimeError as e:
        if "closed" in str(e).lower():
            _reset_google()
        raise e

    _resolved[alias] = getattr(resp, "model_version", None) or alias

    raw = resp.text.strip()
    if "```" in raw:
        m = re.search(r"```(?:json)?\s*(.*?)```", raw, re.S)
        if m:
            raw = m.group(1).strip()
    return json.loads(raw)


def _coerce(data, schema):
    if not isinstance(data, list):
        return data
    array_props = [k for k, v in schema.get("properties", {}).items()
                   if v.get("type") == "array"]
    return {array_props[0]: data} if len(array_props) == 1 else data


def _is_rate_limit(exc) -> bool:
    txt = str(exc).lower()
    return "429" in txt or "quota" in txt or "rate limit" in txt or "resource_exhausted" in txt


def _is_overloaded(exc) -> bool:
    txt = str(exc).lower()
    return "503" in txt or "unavailable" in txt or "overloaded" in txt


def _is_daily_quota(exc) -> bool:
    return "perday" in str(exc).lower().replace("_", "").replace("-", "")


def _retryable(exc) -> bool:
    if _is_daily_quota(exc):
        return False
    txt = str(exc).lower()
    is_closed = "client has been closed" in txt or "closed" in txt
    return _is_rate_limit(exc) or _is_overloaded(exc) or is_closed


def _ask(system, prompt, schema, effort="high", attempts=3, bulk=False):
    delay = 8.0
    for attempt in range(attempts):
        try:
            if PROVIDER == "gemini":
                mdl = GEMINI_MODEL_BULK if bulk else GEMINI_MODEL
                return _coerce(_gemini_json(system, prompt, schema, effort, mdl), schema)
            return _claude_json(system, prompt, schema, effort)
        except Exception as e:  # noqa: BLE001
            if not _retryable(e) or attempt == attempts - 1:
                raise
            motivo = "cliente cerrado" if "closed" in str(e).lower() else ("saturado" if _is_overloaded(e) else "limite de tasa")
            print("[LLM/{}] {}, reintento {}/{} en {:.0f}s".format(
                PROVIDER, motivo, attempt + 1, attempts - 1, delay))
            time.sleep(delay)
            delay *= 2


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------

def _normalize_emotion(value):
    if not value:
        return "Neutral"
    key = str(value).strip().lower()
    for a, b in (("í", "i"), ("ó", "o"), ("á", "a"), ("é", "e"), ("ú", "u")):
        key = key.replace(a, b)
    if key in _EMO_LOOKUP:
        return _EMO_LOOKUP[key]
    aliases = {
        "neutro": "Neutral", "calma": "Neutral", "relajacion": "Neutral",
        "reflexion": "Neutral", "certeza": "Neutral", "seguridad": "Neutral",
        "alegre": "Alegria", "felicidad": "Alegria", "entusiasmo": "Alegria",
        "agrado": "Alegria", "esperanza": "Alegria",
        "pena": "Tristeza", "dolor": "Tristeza", "melancolia": "Tristeza",
        "angustia": "Tristeza", "desesperanza": "Tristeza",
        "ira": "Enojo", "bronca": "Enojo", "molestia": "Enojo", "rabia": "Enojo",
        "impotencia": "Frustracion", "cansancio": "Frustracion",
        "hartazgo": "Frustracion", "resignacion": "Frustracion",
        "ansiedad": "Frustracion", "preocupacion": "Frustracion",
        "duda": "Confusion", "desconcierto": "Confusion", "incertidumbre": "Confusion",
    }
    return aliases.get(key, "Neutral")


def _normalize_summary(data, empty):
    out = {**empty, **{k: data.get(k, empty[k]) for k in empty}}

    riesgo = str(out.get("riesgo") or "").strip().lower()
    riesgo = riesgo.replace("í", "i").replace("á", "a").replace("é", "e")
    alias = {
        "bajo": "Bajo", "leve": "Bajo", "minimo": "Bajo", "nulo": "Bajo",
        "medio": "Medio", "moderado": "Medio", "intermedio": "Medio",
        "alto": "Alto", "elevado": "Alto", "severo": "Alto", "grave": "Alto",
    }
    out["riesgo"] = alias.get(riesgo, "No evaluado")

    for key in ("indicadores", "sugerencias"):
        val = out.get(key)
        if isinstance(val, str):
            partes = [x.strip(" -*•") for x in re.split(r"[\n;]+", val)]
            out[key] = [x for x in partes if x]
        elif not isinstance(val, list):
            out[key] = []
        else:
            out[key] = [str(x).strip() for x in val if str(x).strip()]

    for key in ("resumen", "justificacion_riesgo"):
        if not isinstance(out.get(key), str):
            out[key] = ""

    return out


def _process_chunk(args):
    offset, items = args
    try:
        data = _ask(SYSTEM_TRANSLATE, _chunk_prompt(items), CHUNK_SCHEMA,
                    effort="low", bulk=True)
        out = {}
        for it in data.get("items", []):
            idx = int(it.get("i", -1))
            if 0 <= idx < len(items):
                out[offset + idx] = {
                    "text_en": it.get("en", ""),
                    "emocion": _normalize_emotion(it.get("emocion")),
                }
        return out
    except Exception as e:  # noqa: BLE001
        print("[LLM/{}] chunk {} falló: {}: {}".format(
            PROVIDER, offset, type(e).__name__, e))
        return {}


def translate_and_tag(segments, on_chunk=None):
    if not is_configured():
        for s in segments:
            s.setdefault("text_en", "")
            s.setdefault("emocion", "Neutral")
        return

    payload = [{"text": s["text"], "speaker_label": s.get("role", "?")} for s in segments]
    chunks = [(i, payload[i:i + CHUNK_SIZE]) for i in range(0, len(payload), CHUNK_SIZE)]

    done = 0
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL) as pool:
        for result in pool.map(_process_chunk, chunks):
            for idx, vals in result.items():
                segments[idx].update(vals)
            done += 1
            if on_chunk:
                on_chunk(done, len(chunks))

    for s in segments:
        s.setdefault("text_en", "")
        s.setdefault("emocion", "Neutral")


def clinical_summary(segments, stats):
    empty = {"resumen": "", "riesgo": "No evaluado", "justificacion_riesgo": "",
             "indicadores": [], "sugerencias": []}

    if not is_configured():
        var = "ANTHROPIC_API_KEY" if PROVIDER == "claude" else "GEMINI_API_KEY"
        return {**empty, "resumen": "{} no configurada.".format(var)}

    prompt = _summary_prompt(segments, stats)
    try:
        return _normalize_summary(_ask(SYSTEM_SUMMARY, prompt, SUMMARY_SCHEMA), empty)
    except Exception as e:  # noqa: BLE001
        if PROVIDER == "gemini" and (_is_rate_limit(e) or _is_overloaded(e)):
            print("[LLM/gemini] cupo agotado en {}, reintento con {}".format(
                GEMINI_MODEL, GEMINI_MODEL_BULK))
            try:
                out = _normalize_summary(
                    _ask(SYSTEM_SUMMARY, prompt, SUMMARY_SCHEMA, bulk=True), empty)
                out["resumen"] += (
                    "\n\n[Generado con el modelo liviano por límite de cuota.]")
                return out
            except Exception as e2:  # noqa: BLE001
                e = e2
        print("[LLM/{}] resumen falló: {}: {}".format(PROVIDER, type(e).__name__, e))
        return {**empty, "resumen": "No se pudo generar el resumen: {}".format(e)}