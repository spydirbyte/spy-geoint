"""
sends the image to a vision model and asks for GEOINT-relevant scene
clues - architecture, signage text, vegetation, road/traffic
conventions, terrain. never asks it to identify a person in frame.

location hypothesis is optional and off by default. modern vision models
genuinely do have real zero-shot geolocation ability, especially for
recognizable places - not pretending otherwise. when it's turned on, the
model's own guess comes back clearly separated from the clue list and
labeled as a hypothesis to verify, not a confirmed answer, and it still
gets logged to the clue log the same way, tagged as coming from the AI
rather than the analyst.

BYOK - bring your own key, either Anthropic or OpenAI. nothing gets
billed on our end, the key only ever gets used for the request the
person made and isn't stored anywhere after.
"""

import base64
import requests

TIMEOUT = 60  # vision responses take longer than a typical API call
SEARCH_TIMEOUT = 100  # web-search-augmented calls do multiple internal steps, need more room

CLUE_EXTRACTION_PROMPT = """You are assisting a GEOINT analyst with visual clue extraction from a photograph, for the purpose of narrowing down where it might have been taken. Describe ONLY observable environmental details relevant to geolocation:

- Architecture style, building materials, roof types
- Any visible text/signage - transcribe it exactly, note the language/script
- Vegetation, climate, terrain
- Road markings, traffic signs, driving side, utility pole/wire style
- Vehicle types, license plate format/color if visible (do not attempt to read a plate number)

Do NOT attempt to identify, describe, or speculate about any person visible in the image. Do NOT state a final guess at the location - just list the observable clues. The human analyst will do the synthesis.

Respond as a structured list of clues, one per line, prefixed with the category (e.g. "ARCHITECTURE: ...", "SIGNAGE: ...", "VEGETATION: ...")."""

CLUE_EXTRACTION_WITH_HYPOTHESIS_PROMPT = CLUE_EXTRACTION_PROMPT.replace(
    "Do NOT state a final guess at the location - just list the observable clues. The human analyst will do the synthesis.",
    """After the clue list, on a new line, give your own best-guess hypothesis for where this was taken (region/city/country as specific as you can honestly support), plus a rough confidence level and the reasoning behind it. Prefix this line with "HYPOTHESIS:" exactly. Be clear this is your own inference for the analyst to independently verify, not a confirmed fact - do not state it with more certainty than the visible evidence actually supports."""
)

# structured-output variant of the same instruction, used when a schema is
# attached to the request - same underlying rules (no person ID, no
# overclaiming), just asking for ranked candidates with evidence instead
# of one free-text paragraph, since that's genuinely more useful to an
# analyst deciding what to go verify next
STRUCTURED_GEOINT_PROMPT = """You are assisting a GEOINT analyst with visual clue extraction from a photograph, for the purpose of narrowing down where it might have been taken.

List every observable environmental detail relevant to geolocation as a separate observation: architecture style and materials, visible text/signage (transcribe exactly, note language/script), vegetation and climate, terrain and geology, road markings and infrastructure style, bollards/guardrails/utility poles, vehicle types, and any other distinguishing regional detail.

Then, based only on that evidence, propose ranked location candidates (country and region). For each candidate: state a confidence level of low, medium, or high; list the specific pieces of evidence supporting it; and list concrete search queries the analyst could run to verify or rule it out.

Do NOT attempt to identify, describe, or speculate about any person visible in the image. Do NOT invent exact coordinates or a specific address unless the evidence genuinely supports that level of precision - most photos only support a country or region-level candidate, and that's fine, say so rather than overclaiming. Keep observation (what you can see) and inference (what you think it means) clearly separate."""

GEOINT_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string"},
                    "detail": {"type": "string"},
                },
                "required": ["category", "detail"],
                "additionalProperties": False,
            },
        },
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "country": {"type": "string"},
                    "region": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                    "verification_queries": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["country", "region", "confidence", "evidence", "verification_queries"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["observations", "candidates"],
    "additionalProperties": False,
}


def _b64_and_mime(file_bytes, filename):
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "jpg").lower()
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}.get(ext, "image/jpeg")
    return base64.b64encode(file_bytes).decode(), mime


def analyze_with_anthropic(file_bytes, filename, api_key, model="claude-sonnet-4-5", include_hypothesis=False):
    if not api_key:
        return {"ok": False, "error": "No Anthropic API key provided."}
    b64, mime = _b64_and_mime(file_bytes, filename)
    prompt = CLUE_EXTRACTION_WITH_HYPOTHESIS_PROMPT if include_hypothesis else CLUE_EXTRACTION_PROMPT
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 1024,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                        {"type": "text", "text": prompt},
                    ],
                }],
            },
            timeout=TIMEOUT,
        )
        if resp.status_code == 401:
            return {"ok": False, "error": "Invalid Anthropic API key."}
        if resp.status_code == 429:
            return {"ok": False, "error": "Rate limited by Anthropic - try again shortly."}
        if not resp.ok:
            return {"ok": False, "error": f"Anthropic API error ({resp.status_code}): {resp.text[:300]}"}
        data = resp.json()
        text_blocks = [b["text"] for b in data.get("content", []) if b.get("type") == "text"]
        return {"ok": True, "clues_text": "\n".join(text_blocks), "provider": "anthropic", "model": model}
    except requests.RequestException as e:
        return {"ok": False, "error": f"Network error: {e}"}
    except (KeyError, ValueError) as e:
        return {"ok": False, "error": f"Unexpected response shape from Anthropic: {e}"}


def _explain_openai_429(resp):
    """
    OpenAI returns the same HTTP 429 for two completely different
    problems: genuine rate limiting (wait and retry actually works) and
    no billing/quota set up on the account (waiting does nothing, a
    payment method needs adding at platform.openai.com). The response
    body has a "type"/"code" field that tells them apart - collapsing
    both into one generic "try again shortly" message is actively
    misleading for whichever one isn't rate limiting, and for a brand
    new key, insufficient quota is by far the more likely of the two.
    """
    try:
        error_body = resp.json().get("error", {})
        error_type = (error_body.get("type") or error_body.get("code") or "").lower()
    except (ValueError, AttributeError):
        error_type = ""

    if "insufficient_quota" in error_type or "quota" in error_type:
        return (
            "OpenAI says this account has no usable quota. This almost always means no payment "
            "method is on file at platform.openai.com, or the free trial credit ran out - a ChatGPT "
            "Plus subscription does not include API access, they're billed separately. Add a payment "
            "method under Billing at platform.openai.com, then try again."
        )
    return "Rate limited by OpenAI - genuine request-rate limiting, wait a minute and try again."


def _extract_structured_responses_output(data):
    """
    parses a Responses API result that used the GEOINT_JSON_SCHEMA
    structured output format. returns (observations, candidates,
    citations, refused). structured outputs mode has an explicit
    "refusal" content type distinct from normal text output, which is a
    more reliable signal than pattern-matching refusal-sounding text -
    checked first, before trying to parse anything as the schema.
    """
    import json as _json

    citations = []
    for item in data.get("output", []):
        if item.get("type") != "message":
            continue
        for block in item.get("content", []):
            if block.get("type") == "refusal":
                return [], [], [], True
            if block.get("type") == "output_text":
                for ann in block.get("annotations", []):
                    if ann.get("type") == "url_citation" and ann.get("url"):
                        citations.append({"url": ann["url"], "title": ann.get("title") or ann["url"]})
                try:
                    parsed = _json.loads(block.get("text", "{}"))
                except (ValueError, TypeError):
                    continue
                observations = parsed.get("observations", [])
                candidates = parsed.get("candidates", [])
                seen = set()
                deduped_citations = []
                for c in citations:
                    if c["url"] not in seen:
                        seen.add(c["url"])
                        deduped_citations.append(c)
                return observations, candidates, deduped_citations, False

    return [], [], [], False


def _extract_responses_api_output(data):
    """
    pulls the final text and any url citations out of a Responses API
    result. the output array mixes tool-call items (the actual
    web_search_call, showing what it searched for) with the final
    message item - this only wants the message text and whatever
    sources got cited along the way, not the raw tool-call trace.
    """
    text_parts = []
    citations = []
    for item in data.get("output", []):
        if item.get("type") != "message":
            continue
        for block in item.get("content", []):
            if block.get("type") == "output_text":
                text_parts.append(block.get("text", ""))
                for ann in block.get("annotations", []):
                    if ann.get("type") == "url_citation" and ann.get("url"):
                        citations.append({"url": ann["url"], "title": ann.get("title") or ann["url"]})
    # de-dupe by URL, keep first-seen order
    seen = set()
    deduped = []
    for c in citations:
        if c["url"] not in seen:
            seen.add(c["url"])
            deduped.append(c)
    return "\n".join(text_parts), deduped


_REFUSAL_PATTERNS = (
    "i'm unable to assist", "i am unable to assist", "i can't assist", "i cannot assist",
    "i'm not able to help", "i can't help with", "i cannot help with", "i won't be able to help",
)


def _looks_like_refusal(text):
    """
    giving the model both an image and its own web-search tool, framed
    around geolocating a photo, sometimes gets declined even when a
    plain (non-search) vision call on the same image doesn't - providers
    tend to be warier about the model autonomously taking actions than
    passively describing content. this is a short-text pattern check,
    not a certainty - good enough to trigger a fallback, not good enough
    to assert with confidence that's definitely what happened.
    """
    if not text or len(text.strip()) > 200:
        return False
    lowered = text.lower()
    return any(p in lowered for p in _REFUSAL_PATTERNS)


def _analyze_with_openai_plain(file_bytes, filename, api_key, model, prompt):
    """
    the older Chat Completions path, no web search, no tool use - kept
    around specifically as a fallback for when the search-augmented
    request gets declined, so the analyst still gets the clue extraction
    that was working fine before, instead of a dead end.
    """
    b64, mime = _b64_and_mime(file_bytes, filename)
    data_uri = f"data:{mime};base64,{b64}"
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "max_tokens": 1024,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_uri}},
                ],
            }],
        },
        timeout=TIMEOUT,
    )
    if resp.status_code == 401:
        return {"ok": False, "error": "Invalid OpenAI API key."}
    if resp.status_code == 429:
        return {"ok": False, "error": _explain_openai_429(resp)}
    if not resp.ok:
        return {"ok": False, "error": f"OpenAI API error ({resp.status_code}): {resp.text[:300]}"}
    data = resp.json()
    text = data["choices"][0]["message"]["content"]
    return {"ok": True, "clues_text": text, "provider": "openai", "model": model, "citations": [],
            "fell_back_from_search": True}


def analyze_with_openai(file_bytes, filename, api_key, model="gpt-4o", include_hypothesis=False):
    """
    uses the Responses API (not the older Chat Completions endpoint)
    with the web_search tool always enabled - the model can decide on
    its own to search for whatever distinctive visual pattern it spots
    (road infrastructure style, signage, terrain type) against real
    reference material, the same way a human analyst would, instead of
    answering from training data alone. citations come back with the
    result so the analyst can check the actual sources, not just trust
    a confident-sounding conclusion.

    when include_hypothesis is on, this also requests structured output
    (a json schema) instead of free text - ranked country/region
    candidates, each with a confidence level, the specific evidence
    behind it, and search queries to go verify it, rather than one
    paragraph. same underlying rules either way: no person
    identification, no inventing precision the evidence doesn't support.

    if the search-augmented request gets declined (seen in practice -
    the combination of image + autonomous web search, framed around
    geolocation, is treated more cautiously than a plain vision call),
    this falls back to the plain non-search path automatically rather
    than surfacing a dead-end refusal with nothing useful in it. the
    result is tagged fell_back_from_search so the UI can say so.
    """
    if not api_key:
        return {"ok": False, "error": "No OpenAI API key provided."}
    b64, mime = _b64_and_mime(file_bytes, filename)
    data_uri = f"data:{mime};base64,{b64}"

    fallback_prompt = CLUE_EXTRACTION_WITH_HYPOTHESIS_PROMPT if include_hypothesis else CLUE_EXTRACTION_PROMPT

    request_body = {
        "model": model,
        "input": [{
            "role": "user",
            "content": [
                {"type": "input_text", "text": STRUCTURED_GEOINT_PROMPT if include_hypothesis else CLUE_EXTRACTION_PROMPT},
                {"type": "input_image", "image_url": data_uri},
            ],
        }],
        "tools": [{"type": "web_search"}],
    }
    if include_hypothesis:
        request_body["text"] = {"format": {"type": "json_schema", "name": "geosint_report", "schema": GEOINT_JSON_SCHEMA, "strict": True}}

    try:
        resp = requests.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=request_body,
            timeout=SEARCH_TIMEOUT,
        )
        if resp.status_code == 401:
            return {"ok": False, "error": "Invalid OpenAI API key."}
        if resp.status_code == 429:
            return {"ok": False, "error": _explain_openai_429(resp)}
        if not resp.ok:
            return {"ok": False, "error": f"OpenAI API error ({resp.status_code}): {resp.text[:300]}"}
        data = resp.json()

        if include_hypothesis:
            observations, candidates, citations, refused = _extract_structured_responses_output(data)
            if refused or (not observations and not candidates):
                return _analyze_with_openai_plain(file_bytes, filename, api_key, model, fallback_prompt)
            clues_text = "\n".join(f"{o.get('category', 'NOTE')}: {o.get('detail', '')}" for o in observations)
            return {"ok": True, "clues_text": clues_text, "provider": "openai", "model": model,
                    "citations": citations, "candidates": candidates}

        text, citations = _extract_responses_api_output(data)
        if _looks_like_refusal(text):
            return _analyze_with_openai_plain(file_bytes, filename, api_key, model, fallback_prompt)
        return {"ok": True, "clues_text": text, "provider": "openai", "model": model, "citations": citations}
    except requests.RequestException as e:
        return {"ok": False, "error": f"Network error: {e}"}
    except (KeyError, IndexError, ValueError) as e:
        return {"ok": False, "error": f"Unexpected response shape from OpenAI: {e}"}


def parse_clues(clues_text):
    """
    Splits the model's response into (clues, hypothesis). The HYPOTHESIS:
    line (only present if include_hypothesis was on) gets pulled out
    separately rather than treated as just another clue - it's a
    different kind of thing (an inference to verify, not an observation)
    and the UI shows it differently on purpose.
    """
    clues = []
    hypothesis = None
    for line in clues_text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.upper().startswith("HYPOTHESIS:"):
            hypothesis = line.split(":", 1)[1].strip()
            continue
        if ":" in line:
            category, _, detail = line.partition(":")
            clues.append({"category": category.strip().upper(), "detail": detail.strip()})
        else:
            clues.append({"category": "NOTE", "detail": line})
    return clues, hypothesis


def analyze_image(file_bytes, filename, provider, api_key, model=None, include_hypothesis=False):
    if provider == "anthropic":
        result = analyze_with_anthropic(file_bytes, filename, api_key, model=model or "claude-sonnet-4-5",
                                         include_hypothesis=include_hypothesis)
    elif provider == "openai":
        result = analyze_with_openai(file_bytes, filename, api_key, model=model or "gpt-4o",
                                      include_hypothesis=include_hypothesis)
    else:
        return {"ok": False, "error": f"Unknown provider: {provider}"}

    if result.get("ok"):
        clues, hypothesis = parse_clues(result["clues_text"])
        result["clues"] = clues
        result["ai_hypothesis"] = hypothesis
    return result
