"""AI diagnosis layer. The model only EXPLAINS: it gets text context and returns JSON.
It has no tools and cannot run SQL, shell commands or pipeline operations."""
import json
import os

import requests

from .loader import ROOT, config, contract

REQUIRED = {"incident_id": str, "summary": str, "evidence_refs": list, "likely_cause": str,
            "recommended_actions": list, "risks": list, "confidence": str, "next_checks": list}

FALLBACK = {
    "INC-01": ("Load was interrupted after a partial commit.", "Hypothesis: database connection reset during load.",
               ["Check target transaction settings", "Confirm no other writer touched the batch"]),
    "INC-02": ("The same batch was loaded twice.", "Hypothesis: retry after a timeout without an idempotency check.",
               ["Check whether the first attempt committed", "Check retry settings"]),
    "INC-03": ("Payments do not agree with orders.", "Hypothesis: gateway failures, repeated callbacks and amount errors.",
               ["Compare with the gateway settlement report", "Review mismatched discounts"]),
    "INC-04": ("Source layout no longer matches the contract.", "Hypothesis: the source team changed its export.",
               ["Confirm the change with the source owner", "Check the other source files"]),
    "INC-05": ("Old events arrived after the watermark moved.", "Hypothesis: delayed upload from a source system.",
               ["Check source upload times", "Review the watermark lookback window"]),
    "INC-06": ("Too many invalid rows for the configured limit.", "Hypothesis: missing validation at the source.",
               ["Sample rejected rows with the source owner", "Check the product master"]),
    "UNCLASSIFIED": ("Needs investigation.", "Needs investigation: evidence is insufficient.",
                     ["Collect the worker logs for the failed stage"])}


def _load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def build_context(inc):
    """Only the relevant evidence is sent to the model."""
    refs = {f"E{n}": e for n, e in enumerate(inc["evidence"], 1)}
    refs.update({f"L{n}": line for n, line in enumerate(inc["log_lines"], 1)})
    ctx = {"incident_id": inc["incident_id"], "title": inc["title"], "rule": inc["rule"],
           "severity": inc["severity"], "metrics": inc["impact"], "evidence": refs,
           "allowed_operations": config()["allowed_recovery_operations"]}
    if inc["incident_id"] == "INC-04":
        ctx["schema_contract"] = contract()["columns"]
    return ctx


def fallback(inc, reason):
    summary, cause, nxt = FALLBACK[inc["incident_id"]]
    ctx = build_context(inc)
    return dict(incident_id=inc["incident_id"], summary=f"{summary} ({inc['title']}, {inc['run_id']})",
                evidence_refs=list(ctx["evidence"]), likely_cause=cause,
                recommended_actions=[inc["operation"]] if inc["operation"] else [],
                risks=["Cause is unconfirmed until the next checks are done"],
                confidence="LOW" if inc["incident_id"] == "UNCLASSIFIED" else "MEDIUM",
                next_checks=nxt, mode=f"FALLBACK / DEMO MODE ({reason})")


def validate(text, inc):
    """Structured output contract (A4). Raises ValueError on malformed output."""
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    data = json.loads(text)                      # JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError("response is not a JSON object")
    for key, kind in REQUIRED.items():
        if not isinstance(data.get(key), kind):
            raise ValueError(f"field '{key}' missing or not {kind.__name__}")
    if data["incident_id"] != inc["incident_id"]:
        raise ValueError("wrong incident_id")
    if data["confidence"] not in ("HIGH", "MEDIUM", "LOW"):
        raise ValueError("confidence must be HIGH, MEDIUM or LOW")
    unknown = [str(r) for r in data["evidence_refs"] if str(r) not in build_context(inc)["evidence"]]
    if unknown:
        raise ValueError(f"cites evidence that does not exist: {unknown}")
    return data


def review_action(action):
    """Policy gate for anything the AI proposes."""
    if str(action) in config()["allowed_recovery_operations"]:
        return "REQUIRES HUMAN APPROVAL"
    return "REJECTED (not in allowed_recovery_operations)"


def diagnose(inc, ai_enabled=True):
    _load_env()
    key, url, model = (os.getenv(k) for k in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"))
    if not ai_enabled:
        return fallback(inc, "AI switched off")
    if not (key and url and model):
        return fallback(inc, "no LLM_API_KEY / LLM_BASE_URL / LLM_MODEL in .env")
    prompt = ("You are a data reliability assistant. Use ONLY the context. Never invent numbers. "
              "Label causes as hypotheses. Reply with JSON only, keys: " + ", ".join(REQUIRED) +
              ". evidence_refs are ids like E1 or L1. confidence is HIGH, MEDIUM or LOW. "
              "recommended_actions must be names from allowed_operations.\nContext:\n"
              + json.dumps(build_context(inc)))
    try:
        r = requests.post(url.rstrip("/") + "/chat/completions",
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": model, "temperature": 0,
                                "messages": [{"role": "user", "content": prompt}]}, timeout=30)
        r.raise_for_status()
        data = validate(r.json()["choices"][0]["message"]["content"], inc)
        data["mode"] = f"LIVE AI ({model})"
        return data
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        return fallback(inc, f"AI call failed or malformed: {type(e).__name__}: {str(e)[:120]}")
