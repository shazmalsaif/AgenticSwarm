from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, ValidationError
logger = logging.getLogger(__name__)

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
if _ENV_PATH.exists():
    load_dotenv(dotenv_path=_ENV_PATH)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
BEDROCK_DEFAULT_MODEL = "global.amazon.nova-2-lite-v1:0"
BEDROCK_DEFAULT_REGION = "ap-south-1"

KNOWN_PROVIDERS: set[str] = {
    "bedrock",
    "aws",
    "aws_bedrock",
    "amazon_bedrock",
    "bedrock_converse",
    "google",
    "gemini",
    "google_genai",
    "openai",
    "openrouter",
    "deterministic",
    "local",
    "offline",
}


def parse_provider_and_model(
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Parse provider and model_name without breaking OpenRouter ':free' or Bedrock ':0' suffixes."""
    parsed_provider = (provider or "").strip().lower() or None
    parsed_model = (model_name or "").strip() or None

    if parsed_model and ":" in parsed_model:
        prefix, rest = parsed_model.split(":", 1)
        pref_clean = prefix.strip().lower()
        if pref_clean in KNOWN_PROVIDERS:
            if not parsed_provider:
                parsed_provider = pref_clean
            parsed_model = rest.strip() or None

    if parsed_provider in ("google", "gemini"):
        parsed_provider = "google_genai"
    elif parsed_provider in ("aws", "aws_bedrock", "amazon_bedrock", "bedrock_converse"):
        parsed_provider = "bedrock"

    if not parsed_provider and parsed_model:
        low_model = parsed_model.lower()
        if low_model.startswith(("global.amazon.", "apac.amazon.", "us.amazon.", "eu.amazon.", "amazon.nova")):
            parsed_provider = "bedrock"
        elif "/" in parsed_model or parsed_model.endswith(":free"):
            parsed_provider = "openrouter"

    return parsed_provider, parsed_model


AVAILABLE_MODELS: list[dict[str, str]] = [
    {
        "id": "bedrock:global.amazon.nova-2-lite-v1:0",
        "provider": "bedrock",
        "model_name": "global.amazon.nova-2-lite-v1:0",
        "label": "Amazon Nova 2 Lite • AWS Bedrock Global (Recommended)",
    },
    {
        "id": "bedrock:apac.amazon.nova-pro-v1:0",
        "provider": "bedrock",
        "model_name": "apac.amazon.nova-pro-v1:0",
        "label": "Amazon Nova Pro • AWS Bedrock APAC",
    },
    {
        "id": "google_genai:gemini-helium",
        "provider": "google_genai",
        "model_name": "gemini-helium",
        "label": "Gemini Helium • Google AI Studio Free Tier (Recommended)",
    },
    {
        "id": "google_genai:gemini-4-hydrogen",
        "provider": "google_genai",
        "model_name": "gemini-4-hydrogen",
        "label": "Gemini 4 Hydrogen • Google AI Studio Free Tier",
    },
    {
        "id": "openrouter:openrouter/free",
        "provider": "openrouter",
        "model_name": "openrouter/free",
        "label": "OpenRouter Free • Auto Free Router",
    },
    {
        "id": "openrouter:baidu/ernie-5.5-flash-preview:free",
        "provider": "openrouter",
        "model_name": "baidu/ernie-5.5-flash-preview:free",
        "label": "OpenRouter Free • Baidu ERNIE 5.5 Flash Preview",
    },
    {
        "id": "openrouter:google/gemma-3-27b-it:free",
        "provider": "openrouter",
        "model_name": "google/gemma-3-27b-it:free",
        "label": "OpenRouter Free • Gemma 3 27B IT",
    },
    {
        "id": "openrouter:meta-llama/llama-3.3-70b-instruct:free",
        "provider": "openrouter",
        "model_name": "meta-llama/llama-3.3-70b-instruct:free",
        "label": "OpenRouter Free • Llama 3.3 70B Instruct",
    },
    {
        "id": "openrouter:deepseek/deepseek-chat-v3-0324:free",
        "provider": "openrouter",
        "model_name": "deepseek/deepseek-chat-v3-0324:free",
        "label": "OpenRouter Free • DeepSeek V3 0324",
    },
    {
        "id": "google_genai:gemini-3.8-flash",
        "provider": "google_genai",
        "model_name": "gemini-3.8-flash",
        "label": "Gemini 3.8 Flash",
    },
    {
        "id": "google_genai:gemini-3.8-pro",
        "provider": "google_genai",
        "model_name": "gemini-3.8-pro",
        "label": "Gemini 3.8 Pro — Deep Reasoning",
    },
    {
        "id": "google_genai:gemini-2.5-flash",
        "provider": "google_genai",
        "model_name": "gemini-2.5-flash",
        "label": "Gemini 2.5 Flash",
    },
    {
        "id": "google_genai:gemini-2.5-pro",
        "provider": "google_genai",
        "model_name": "gemini-2.5-pro",
        "label": "Gemini 2.5 Pro",
    },
    {
        "id": "google_genai:gemini-2.0-flash",
        "provider": "google_genai",
        "model_name": "gemini-2.0-flash",
        "label": "Gemini 2.0 Flash",
    },
    {
        "id": "openrouter:google/gemini-2.5-flash",
        "provider": "openrouter",
        "model_name": "google/gemini-2.5-flash",
        "label": "OpenRouter • Gemini 2.5 Flash",
    },
    {
        "id": "openrouter:anthropic/claude-3.5-sonnet",
        "provider": "openrouter",
        "model_name": "anthropic/claude-3.5-sonnet",
        "label": "OpenRouter • Claude 3.5 Sonnet",
    },
    {
        "id": "openrouter:openai/gpt-4o-mini",
        "provider": "openrouter",
        "model_name": "openai/gpt-4o-mini",
        "label": "OpenRouter • GPT-4o Mini",
    },
    {
        "id": "openai:gpt-4o-mini",
        "provider": "openai",
        "model_name": "gpt-4o-mini",
        "label": "OpenAI • GPT-4o Mini",
    },
    {
        "id": "openai:gpt-4o",
        "provider": "openai",
        "model_name": "gpt-4o",
        "label": "OpenAI • GPT-4o",
    },
]

_DISCOVERED_GOOGLE_MODELS_CACHE: Optional[list[str]] = None
_DISCOVERED_OPENROUTER_FREE_MODELS_CACHE: Optional[list[str]] = None
_UNAVAILABLE_MODELS: set[str] = set()
_WORKING_BEDROCK_MODEL: Optional[str] = None
_WORKING_GOOGLE_MODEL: Optional[str] = None
_WORKING_OPENROUTER_MODEL: Optional[str] = None


def _discover_openrouter_free_models() -> list[str]:
    """Query OpenRouter live catalog for currently active ':free' models, sorting non-reasoning instruct models first."""
    global _DISCOVERED_OPENROUTER_FREE_MODELS_CACHE
    if _DISCOVERED_OPENROUTER_FREE_MODELS_CACHE is not None:
        return list(_DISCOVERED_OPENROUTER_FREE_MODELS_CACHE)

    found: list[str] = []
    try:
        import httpx

        resp = httpx.get(f"{OPENROUTER_BASE_URL}/models", timeout=8.0)
        if resp.status_code < 400:
            items = resp.json().get("data") or []
            raw_ids = [
                str(m.get("id") or "").strip()
                for m in items
                if isinstance(m, dict) and str(m.get("id") or "").strip().endswith(":free")
            ]

            def _rank(mid: str) -> tuple[int, str]:
                low = mid.lower()
                is_reasoning = any(tok in low for tok in ("think", "-r1", "reason", "qwq", "preview"))
                score = 50 if is_reasoning else 0
                if any(tok in low for tok in ("gemma-3-27b", "llama-3.3-70b", "deepseek-chat", "mistral", "qwen")):
                    score -= 20
                elif any(tok in low for tok in ("llama", "gemma", "qwen")):
                    score -= 10
                if "instruct" in low or "-it:" in low:
                    score -= 5
                return (score, low)

            found = sorted(dict.fromkeys(raw_ids), key=_rank)[:12]
    except Exception as exc:
        logger.debug("[AgentSwarm LLM] OpenRouter model discovery skipped: %s", exc)

    if found:
        _DISCOVERED_OPENROUTER_FREE_MODELS_CACHE = found
    return list(found)


_GOOGLE_BLOCKED_TOKENS = (
    "embedding",
    "imagen",
    "image",
    "nano-banana",
    "tts",
    "audio",
    "veo",
    "robotics",
    "live",
    "2.5-flash-lite",
    "2.0-flash-lite",
    "1.5",
)


def _is_supported_google_chat_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    return "gemini" in low and not any(tok in low for tok in _GOOGLE_BLOCKED_TOKENS)


def _discover_google_models(api_key: Optional[str] = None) -> list[str]:
    global _DISCOVERED_GOOGLE_MODELS_CACHE
    if _DISCOVERED_GOOGLE_MODELS_CACHE is not None:
        return list(_DISCOVERED_GOOGLE_MODELS_CACHE)

    resolved_key = (api_key or os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    if not resolved_key:
        return []

    found: list[str] = []
    try:
        from google import genai

        client = genai.Client(api_key=resolved_key)
        for m in client.models.list():
            name = str(getattr(m, "name", "") or "")
            if name.startswith("models/"):
                name = name[len("models/"):]
            if _is_supported_google_chat_model(name):
                if name not in found:
                    found.append(name)
    except Exception as exc:
        logger.debug("[AgentSwarm LLM] Google model discovery skipped: %s", exc)

    if found:
        _DISCOVERED_GOOGLE_MODELS_CACHE = found
    return list(found)


def _get_configured_providers() -> dict[str, bool]:
    if _ENV_PATH.exists():
        load_dotenv(dotenv_path=_ENV_PATH, override=True)
    return {
        "bedrock": bool((os.getenv("AWS_BEARER_TOKEN_BEDROCK") or os.getenv("BEDROCK_API_KEY") or "").strip()),
        "google_genai": bool((os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()),
        "openrouter": bool((os.getenv("OPENROUTER_API_KEY") or "").strip()),
        "openai": bool((os.getenv("OPENAI_API_KEY") or "").strip()),
    }


def list_available_models() -> dict[str, Any]:
    configured_providers = _get_configured_providers()
    env_provider = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if env_provider in ("google", "gemini"):
        env_provider = "google_genai"
    elif env_provider in ("aws", "aws_bedrock", "amazon_bedrock", "bedrock_converse"):
        env_provider = "bedrock"

    if env_provider and configured_providers.get(env_provider):
        default_provider = env_provider
    elif configured_providers["bedrock"]:
        default_provider = "bedrock"
    elif configured_providers["google_genai"]:
        default_provider = "google_genai"
    elif configured_providers["openrouter"]:
        default_provider = "openrouter"
    elif configured_providers["openai"]:
        default_provider = "openai"
    else:
        default_provider = "bedrock"

    discovered_google = _discover_google_models() if configured_providers["google_genai"] else []

    env_model = (os.getenv("LLM_MODEL") or "").strip()
    if env_model:
        default_model = env_model
    elif default_provider == "bedrock":
        default_model = (os.getenv("BEDROCK_MODEL") or BEDROCK_DEFAULT_MODEL).strip()
    elif default_provider == "openrouter":
        default_model = (os.getenv("OPENROUTER_MODEL") or "openrouter/free").strip()
    elif default_provider == "google_genai":
        explicit_gemini = (os.getenv("GEMINI_MODEL") or "").strip()
        if explicit_gemini:
            default_model = explicit_gemini
        elif discovered_google:
            preferred = [
                m for m in ("gemini-helium", "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.5-flash", "gemini-2.0-flash")
                if m in discovered_google
            ]
            default_model = preferred[0] if preferred else discovered_google[0]
        else:
            default_model = "gemini-helium"
    elif default_provider == "openai":
        default_model = (os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip()
    else:
        default_model = ""

    models_out = [{**entry, "configured": bool(configured_providers.get(entry["provider"], False))} for entry in AVAILABLE_MODELS]
    known_ids = {m["id"] for m in models_out}
    for g_model in discovered_google[:8]:
        gid = f"google_genai:{g_model}"
        if gid not in known_ids:
            models_out.append(
                {
                    "id": gid,
                    "provider": "google_genai",
                    "model_name": g_model,
                    "label": f"{g_model} (Verified Key Model)",
                    "configured": True,
                }
            )
            known_ids.add(gid)

    return {
        "default_provider": default_provider,
        "default_model": default_model,
        "configured_providers": configured_providers,
        "models": models_out,
    }


def _extract_json_payload(raw_text: str) -> Any:
    """Extract and parse a JSON object or array from raw LLM output."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text or "", flags=re.S | re.I).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, (dict, list)):
            return parsed
    except Exception:
        pass

    for block in re.findall(r"```(?:[a-zA-Z0-9_-]+)?\s*(.*?)```", cleaned, flags=re.S):
        block_clean = block.strip()
        try:
            parsed = json.loads(block_clean)
            if isinstance(parsed, (dict, list)):
                return parsed
        except Exception:
            pass
        for idx, ch in enumerate(block_clean):
            if ch in "{[":
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(block_clean[idx:])
                    if isinstance(parsed, (dict, list)):
                        return parsed
                except Exception:
                    continue

    brace_positions = [idx for idx, ch in enumerate(cleaned) if ch in "{["]
    if brace_positions:
        first_idx = brace_positions[0]
        last_char = "}" if cleaned[first_idx] == "{" else "]"
        last_idx = cleaned.rfind(last_char)
        if last_idx > first_idx:
            try:
                parsed = json.loads(cleaned[first_idx : last_idx + 1])
                if isinstance(parsed, (dict, list)):
                    return parsed
            except Exception:
                pass
        decoder = json.JSONDecoder()
        for idx in brace_positions:
            try:
                parsed, _ = decoder.raw_decode(cleaned[idx:])
                if isinstance(parsed, (dict, list)):
                    return parsed
            except Exception:
                continue

    raise ValueError(f"Could not extract valid JSON object or array from response: {cleaned[:240]}")


def _build_compact_schema_hint(schema: type[BaseModel]) -> str:
    """Return a concise JSON skeleton example so free models adhere cleanly without $defs noise."""
    name = getattr(schema, "__name__", "")
    if name == "SupervisorTurnDecision":
        return json.dumps(
            {
                "thought": "<concise reasoning from live DOM, PlannerMemory checklist, and latest observation>",
                "decision": "act | request_persona | finish",
                "active_task_id": "<checklist item id, e.g. T1>",
                "persona_brief": "<required ONLY when decision is request_persona; concise description of visible form/workflow needing synthetic data>",
                "checklist_updates": [
                    {
                        "id": "T1",
                        "title": "<concise E2E task title>",
                        "status": "pending | in_progress | done | failed | blocked",
                        "result_note": "<observed outcome or reason>",
                    }
                ],
                "actions": [
                    {
                        "step_number": 1,
                        "action": "click | fill | press | select | scroll | assert_visible | wait",
                        "description": "<concise intent; batch 1-6 cohesive actions on the current view>",
                        "locator_strategy": "role | label | placeholder | text | testid",
                        "role": "button | link | textbox | tab | checkbox | combobox | heading",
                        "target_hint": "<exact visible element name from live DOM>",
                        "nth": "Optional 0-based integer when multiple visible elements share the same name (shown as nth=0, nth=1 in live DOM), else null",
                        "input_value": None,
                        "expected_outcome": "<observable UI or DOM change expected>",
                    }
                ],
                "completion_summary": "<required when decision is finish>",
            },
            indent=2,
        )
    if name == "PersonaSuiteResult":
        return json.dumps(
            {
                "target_url": "https://example.com",
                "personas": [
                    {
                        "persona_id": "PRS-01",
                        "name": "Persona Name",
                        "role": "User Role",
                        "behavior_profile": "methodical",
                        "goals": ["Primary goal"],
                        "synthetic_data": {"email": "qa.synthetic@example.com"},
                        "target_scenarios": ["GOAL-01"],
                        "risk_focus": "Specific edge case focus",
                    }
                ],
            },
            indent=2,
        )
    if name == "TriageDiagnosis":
        return json.dumps(
            {
                "failure_id": "FAIL-001",
                "category": "NAVIGATION_MISSING | OVERLAY_BLOCKING | SELECTOR_DRIFT | BACKEND_API_ERROR | NETWORK_TIMEOUT | ASSERTION_FAILURE | CONSOLE_EXCEPTION",
                "severity": "critical | high | medium | low",
                "confidence": 0.9,
                "root_cause_summary": "Concise root cause",
                "verdict": "Short verdict",
                "needs_healing": False,
                "recommended_next_agent": "healing_agent | human_review | retry_verification",
                "evidence_highlights": ["Supporting clue"],
            },
            indent=2,
        )
    if name == "HealingSuggestion":
        framework_patch = {
            "framework": "playwright | cypress | selenium",
            "healed_selector": "Resilient accessible locator",
            "code_snippet": "Wait for blocking overlay hidden if present, then use getByRole/getByLabel/getByText",
            "explanation": "Why this locator works and never silently skips blockers",
        }
        return json.dumps(
            {
                "failure_id": "FAIL-001",
                "failed_selector": "#broken-selector",
                "primary_healed_locator": "getByRole('button', { name: 'Submit' })",
                "locator_strategy": "aria_role",
                "confidence": 0.9,
                "rationale": "Why this accessible locator resists DOM drift",
                "playwright": {**framework_patch, "framework": "playwright"},
                "cypress": {**framework_patch, "framework": "cypress"},
                "selenium": {**framework_patch, "framework": "selenium"},
            },
            indent=2,
        )
    return json.dumps(schema.model_json_schema(), indent=2)


def _normalize_priority(raw_val: Any, default: str = "medium") -> str:
    val = str(raw_val or "").strip().lower()
    if val in ("critical", "high", "medium", "low"):
        return val
    if val in ("p0", "blocker", "urgent", "highest", "sev1", "s1"):
        return "critical"
    if val in ("p1", "important", "major", "sev2", "s2"):
        return "high"
    if val in ("p2", "normal", "moderate", "standard", "sev3", "s3"):
        return "medium"
    if val in ("p3", "p4", "minor", "trivial", "lowest", "sev4", "s4"):
        return "low"
    return default


def _to_str_list(raw_val: Any) -> list[str]:
    if isinstance(raw_val, str):
        s = raw_val.strip()
        return [s] if s else []
    if isinstance(raw_val, list):
        return [str(x).strip() for x in raw_val if x is not None and str(x).strip()]
    return []


def _unwrap_payload_dict(parsed: Any, wrapper_keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(parsed, dict):
        return {}
    current: dict[str, Any] = dict(parsed)
    for _ in range(2):
        unwrapped = False
        for key in wrapper_keys:
            inner = current.get(key)
            if isinstance(inner, dict):
                current = dict(inner)
                unwrapped = True
                break
        if unwrapped:
            continue
        if len(current) == 1:
            only_val = next(iter(current.values()))
            if isinstance(only_val, dict):
                current = dict(only_val)
                continue
        break
    return current


def _strip_has_text_css(raw_name: str, raw_role: Optional[str]) -> tuple[str, Optional[str], Optional[str]]:
    """Convert accidental ':has-text("Foo")' output into pure accessible name + strategy."""
    m = re.match(r"^(?:([a-zA-Z0-9_-]+):has-text|:has-text)\(\s*['\"]([^'\"]+)['\"]\s*\)$", raw_name.strip())
    if not m:
        return raw_name, raw_role, None
    tag = (m.group(1) or "").lower()
    txt = m.group(2).strip()
    if tag in ("button", "a") and not raw_role:
        return txt, ("link" if tag == "a" else "button"), "role"
    return txt, raw_role, ("role" if raw_role else "text")


def _normalize_step_plan_list(raw_steps: Any, max_items: int = 6) -> list[dict[str, Any]]:
    """Normalize a raw list of planned browser actions into validated TestStepPlan dicts."""
    if not isinstance(raw_steps, list):
        return []
    allowed_actions = {"click", "fill", "press", "select", "scroll", "assert_visible", "wait"}
    allowed_strategies = {"role", "label", "placeholder", "text", "testid"}
    norm_steps: list[dict[str, Any]] = []
    for s_idx, raw_s in enumerate(raw_steps[:max_items], start=1):
        if not isinstance(raw_s, dict):
            continue
        act_raw = str(raw_s.get("action") or raw_s.get("action_type") or raw_s.get("type") or "click").strip().lower()
        if act_raw == "wait_for_visible":
            act_raw = "wait"
        elif act_raw not in allowed_actions:
            act_raw = "click"
        strat_raw = str(raw_s.get("locator_strategy") or raw_s.get("strategy") or "").strip().lower()
        role_raw = str(raw_s.get("role") or "").strip().lower() or None
        target_raw = raw_s.get("target_hint")
        if target_raw is None:
            target_raw = raw_s.get("name") or raw_s.get("target") or raw_s.get("selector")
        target_str = str(target_raw).strip() if target_raw is not None and str(target_raw).strip() else None
        if target_str:
            cleaned_name, cleaned_role, inferred_strat = _strip_has_text_css(target_str, role_raw)
            target_str = cleaned_name
            if cleaned_role:
                role_raw = cleaned_role
            if inferred_strat and not strat_raw:
                strat_raw = inferred_strat
        if strat_raw not in allowed_strategies:
            strat_raw = "role" if role_raw else "text"
        val_raw = raw_s.get("input_value")
        if val_raw is None:
            val_raw = raw_s.get("value")
        val_str = str(val_raw) if val_raw is not None and str(val_raw) != "" else None
        raw_nth = raw_s.get("nth")
        nth_val: Optional[int] = None
        if isinstance(raw_nth, int) and not isinstance(raw_nth, bool) and raw_nth >= 0:
            nth_val = raw_nth
        elif isinstance(raw_nth, str) and raw_nth.strip().isdigit():
            nth_val = int(raw_nth.strip())
        desc_str = str(raw_s.get("description") or "").strip() or f"{act_raw} {target_str or val_str or ''}".strip()
        norm_steps.append(
            {
                "step_number": s_idx,
                "action": act_raw,
                "description": desc_str,
                "locator_strategy": strat_raw,
                "role": role_raw,
                "target_hint": target_str,
                "nth": nth_val,
                "input_value": val_str,
                "expected_outcome": str(raw_s.get("expected_outcome") or "").strip(),
            }
        )
    return norm_steps


def _coerce_structured_payload(schema: type[BaseModel], parsed: Any) -> Any:
    """Normalize minor free-model JSON variations before Pydantic validation."""
    name = getattr(schema, "__name__", "")

    if name == "SupervisorTurnDecision":
        if not isinstance(parsed, dict):
            raise ValueError("SupervisorTurnDecision payload must be a JSON object.")
        data = _unwrap_payload_dict(
            parsed,
            ("turn", "turn_decision", "decision_result", "supervisor_decision", "result", "data", "output"),
        )
        raw_dec = str(data.get("decision") or data.get("status") or "act").strip().lower()
        if raw_dec in ("finish", "done", "complete", "completed", "stop"):
            decision = "finish"
        elif raw_dec in ("request_persona", "persona", "need_persona", "create_persona"):
            decision = "request_persona"
        else:
            decision = "act"

        allowed_statuses = {"pending", "in_progress", "done", "failed", "blocked"}
        norm_updates: list[dict[str, Any]] = []
        raw_updates = data.get("checklist_updates") or data.get("checklist") or []
        if isinstance(raw_updates, list):
            for idx, item in enumerate(raw_updates[:20], start=1):
                if not isinstance(item, dict):
                    continue
                status_raw = str(item.get("status") or "pending").strip().lower()
                if status_raw not in allowed_statuses:
                    status_raw = "pending"
                tid = str(item.get("id") or item.get("task_id") or f"T{idx}").strip() or f"T{idx}"
                norm_updates.append(
                    {
                        "id": tid,
                        "title": str(item.get("title") or item.get("name") or tid).strip(),
                        "status": status_raw,
                        "result_note": str(item.get("result_note") or item.get("note") or item.get("result") or "").strip(),
                    }
                )

        actions = _normalize_step_plan_list(data.get("actions") or data.get("steps"), max_items=6)
        if decision == "act" and not actions:
            raise ValueError("SupervisorTurnDecision with decision='act' must include at least 1 action.")
        return {
            "thought": str(data.get("thought") or data.get("reasoning") or "").strip(),
            "decision": decision,
            "active_task_id": str(data.get("active_task_id") or data.get("task_id") or "T1").strip() or "T1",
            "persona_brief": str(data.get("persona_brief") or data.get("persona_request") or "").strip(),
            "checklist_updates": norm_updates,
            "actions": actions,
            "completion_summary": str(data.get("completion_summary") or data.get("summary") or "").strip(),
        }

    if name == "PersonaSuiteResult":
        if isinstance(parsed, list):
            data = {"personas": parsed}
        elif isinstance(parsed, dict):
            data = _unwrap_payload_dict(parsed, ("persona_suite", "suite", "result", "data", "output", "response"))
            if "personas" not in data:
                for alt_key in ("user_personas", "users", "profiles"):
                    if alt_key in data:
                        data["personas"] = data[alt_key]
                        break
        else:
            raise ValueError("PersonaSuiteResult payload must be a JSON object or array.")

        raw_personas = data.get("personas")
        if not isinstance(raw_personas, list) or not raw_personas:
            raise ValueError("LLM output did not include any personas.")

        norm_personas: list[dict[str, Any]] = []
        for idx, raw_p in enumerate(raw_personas, start=1):
            if not isinstance(raw_p, dict):
                continue
            synth = raw_p.get("synthetic_data")
            norm_personas.append(
                {
                    "persona_id": str(raw_p.get("persona_id") or raw_p.get("id") or f"PRS-{idx:02d}").strip() or f"PRS-{idx:02d}",
                    "name": str(raw_p.get("name") or f"Persona {idx}").strip(),
                    "role": str(raw_p.get("role") or "QA Explorer").strip(),
                    "behavior_profile": str(raw_p.get("behavior_profile") or raw_p.get("behavior") or "methodical").strip(),
                    "goals": _to_str_list(raw_p.get("goals")),
                    "synthetic_data": dict(synth) if isinstance(synth, dict) else {},
                    "target_scenarios": _to_str_list(raw_p.get("target_scenarios") or raw_p.get("scenarios")),
                    "risk_focus": str(raw_p.get("risk_focus") or "").strip(),
                }
            )
        if not norm_personas:
            raise ValueError("LLM output did not contain any valid personas.")

        return {
            "target_url": str(data.get("target_url") or data.get("url") or "").strip(),
            "personas": norm_personas,
            "generated_by": str(data.get("generated_by") or "langchain"),
        }

    if name == "TriageDiagnosis" and isinstance(parsed, dict):
        data = _unwrap_payload_dict(parsed, ("diagnosis", "triage_diagnosis", "triage", "result", "data", "output"))
        raw_cat = str(data.get("category") or "ASSERTION_FAILURE").strip().upper().replace(" ", "_")
        allowed_cats = {
            "NAVIGATION_MISSING",
            "OVERLAY_BLOCKING",
            "SELECTOR_DRIFT",
            "BACKEND_API_ERROR",
            "NETWORK_TIMEOUT",
            "ASSERTION_FAILURE",
            "CONSOLE_EXCEPTION",
        }
        if raw_cat not in allowed_cats:
            if "NAVIGATION" in raw_cat or "BLANK" in raw_cat:
                raw_cat = "NAVIGATION_MISSING"
            elif "OVERLAY" in raw_cat or "MODAL" in raw_cat:
                raw_cat = "OVERLAY_BLOCKING"
            elif "SELECTOR" in raw_cat or "LOCATOR" in raw_cat:
                raw_cat = "SELECTOR_DRIFT"
            elif "TIMEOUT" in raw_cat or "NETWORK" in raw_cat:
                raw_cat = "NETWORK_TIMEOUT"
            elif "CONSOLE" in raw_cat or "JS" in raw_cat:
                raw_cat = "CONSOLE_EXCEPTION"
            elif "API" in raw_cat or "BACKEND" in raw_cat or "500" in raw_cat:
                raw_cat = "BACKEND_API_ERROR"
            else:
                raw_cat = "ASSERTION_FAILURE"
        needs_healing = bool(data.get("needs_healing", raw_cat == "SELECTOR_DRIFT"))
        raw_next = str(data.get("recommended_next_agent") or ("healing_agent" if needs_healing else "human_review")).strip().lower()
        if raw_next not in ("healing_agent", "human_review", "retry_verification"):
            raw_next = "healing_agent" if needs_healing else "human_review"
        try:
            conf = float(data.get("confidence", 0.7))
        except Exception:
            conf = 0.7
        return {
            "failure_id": str(data.get("failure_id") or "FAIL-001").strip(),
            "category": raw_cat,
            "severity": _normalize_priority(data.get("severity"), default="medium"),
            "confidence": max(0.0, min(1.0, conf)),
            "root_cause_summary": str(data.get("root_cause_summary") or data.get("summary") or "Failure diagnosed by TriageAgent.").strip(),
            "verdict": str(data.get("verdict") or raw_cat).strip(),
            "needs_healing": needs_healing,
            "recommended_next_agent": raw_next,
            "evidence_highlights": _to_str_list(data.get("evidence_highlights")),
        }

    if name == "HealingSuggestion" and isinstance(parsed, dict):
        data = _unwrap_payload_dict(parsed, ("healing_suggestion", "healing", "suggestion", "result", "data", "output"))
        primary = str(data.get("primary_healed_locator") or data.get("healed_selector") or "getByRole('button')").strip()
        try:
            conf = float(data.get("confidence", 0.8))
        except Exception:
            conf = 0.8

        def _coerce_fw(fw_name: str, default_code: str) -> dict[str, str]:
            raw_fw = data.get(fw_name)
            if isinstance(raw_fw, dict):
                return {
                    "framework": fw_name,
                    "healed_selector": str(raw_fw.get("healed_selector") or primary).strip(),
                    "code_snippet": str(raw_fw.get("code_snippet") or default_code).strip(),
                    "explanation": str(raw_fw.get("explanation") or f"Resilient {fw_name} locator.").strip(),
                }
            return {
                "framework": fw_name,
                "healed_selector": primary,
                "code_snippet": default_code,
                "explanation": f"Resilient {fw_name} locator.",
            }

        return {
            "failure_id": str(data.get("failure_id") or "FAIL-001").strip(),
            "failed_selector": str(data.get("failed_selector") or "").strip() or "unknown",
            "primary_healed_locator": primary,
            "locator_strategy": str(data.get("locator_strategy") or "aria_role").strip(),
            "confidence": max(0.0, min(1.0, conf)),
            "rationale": str(data.get("rationale") or "Resilient accessible selector synthesized from DOM context.").strip(),
            "playwright": _coerce_fw("playwright", f"await page.{primary}.click();"),
            "cypress": _coerce_fw("cypress", f"cy.findByRole('button').click();"),
            "selenium": _coerce_fw("selenium", "driver.find_element(By.CSS_SELECTOR, 'button').click()"),
        }

    return parsed


class _OpenRouterChatModel(BaseChatModel):
    """httpx-powered LangChain chat model for OpenRouter with timeout & transient retry support."""

    model_name: str
    api_key: str
    temperature: float = 0.2
    base_url: str = OPENROUTER_BASE_URL
    timeout_s: float = 35.0
    max_attempts: int = 2

    @property
    def _llm_type(self) -> str:
        return "openrouter-chat"

    @staticmethod
    def _convert_messages(messages: list[BaseMessage]) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for msg in messages:
            role = "user"
            msg_type = getattr(msg, "type", "")
            if msg_type == "system":
                role = "system"
            elif msg_type == "ai":
                role = "assistant"
            content = msg.content if isinstance(msg.content, str) else json.dumps(msg.content)
            out.append({"role": role, "content": content})
        return out

    def _call_api(self, messages: list[dict[str, str]]) -> str:
        import httpx

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_attempts):
            try:
                resp = httpx.post(
                    f"{self.base_url.rstrip('/')}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "http://localhost:8000",
                        "X-Title": "AgentSwarm QA",
                    },
                    json={
                        "model": self.model_name,
                        "messages": messages,
                        "temperature": self.temperature,
                        "max_tokens": 2048,
                    },
                    timeout=self.timeout_s,
                )
                if resp.status_code in (429, 502, 503, 504) and attempt + 1 < self.max_attempts:
                    time.sleep(1.5)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"OpenRouter HTTP {resp.status_code} for '{self.model_name}': {resp.text[:400]}")
                data = resp.json()
                if "error" in data and data["error"]:
                    raise RuntimeError(f"OpenRouter error for '{self.model_name}': {data['error']}")
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError(f"OpenRouter returned empty choices for '{self.model_name}': {str(data)[:300]}")
                msg_obj = choices[0].get("message") or {}
                content = msg_obj.get("content") or ""
                if isinstance(content, list):
                    content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
                text_out = str(content).strip()
                if not text_out:
                    reasoning = str(msg_obj.get("reasoning") or msg_obj.get("reasoning_content") or "").strip()
                    if reasoning and ("{" in reasoning or "[" in reasoning):
                        return reasoning
                    if attempt + 1 < self.max_attempts:
                        time.sleep(1.5)
                        continue
                    finish_reason = choices[0].get("finish_reason")
                    raise RuntimeError(
                        f"OpenRouter returned empty content for '{self.model_name}' (finish_reason={finish_reason})"
                    )
                return str(content)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt + 1 < self.max_attempts:
                    time.sleep(1.5)
                    continue
                raise RuntimeError(f"OpenRouter timeout/transport error for '{self.model_name}': {exc}") from exc

        raise RuntimeError(f"OpenRouter request failed for '{self.model_name}': {last_exc}")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Optional[list[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> ChatResult:
        text = self._call_api(self._convert_messages(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        schema_hint = _build_compact_schema_hint(schema)

        def _invoke_structured(prompt_val: Any) -> Any:
            if hasattr(prompt_val, "to_messages"):
                lc_msgs = prompt_val.to_messages()
            elif isinstance(prompt_val, list):
                lc_msgs = prompt_val
            else:
                lc_msgs = [HumanMessage(content=str(prompt_val))]

            api_msgs = self._convert_messages(lc_msgs)
            instruction = (
                "\n\nIMPORTANT OUTPUT REQUIREMENT:\n"
                "Return ONLY a single valid JSON object (no markdown fences, no commentary, no extra text) "
                "matching this JSON structure:\n"
                f"{schema_hint}"
            )
            if api_msgs and api_msgs[-1]["role"] == "user":
                api_msgs[-1] = {**api_msgs[-1], "content": api_msgs[-1]["content"] + instruction}
            else:
                api_msgs.append({"role": "user", "content": instruction})

            raw_text = self._call_api(api_msgs)
            parsed = _extract_json_payload(raw_text)
            coerced = _coerce_structured_payload(schema, parsed)
            return schema.model_validate(coerced)

        return RunnableLambda(_invoke_structured)


class _BedrockConverseChatModel(BaseChatModel):
    """httpx-powered LangChain chat model for Amazon Bedrock Converse API using bearer API keys."""

    model_name: str = BEDROCK_DEFAULT_MODEL
    api_key: str
    region: str = BEDROCK_DEFAULT_REGION
    temperature: float = 0.2
    timeout_s: float = 45.0
    max_attempts: int = 2

    @property
    def _llm_type(self) -> str:
        return "bedrock-converse-chat"

    @staticmethod
    def _convert_messages(messages: list[BaseMessage]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
        system_parts: list[str] = []
        converse_msgs: list[dict[str, Any]] = []
        for msg in messages:
            msg_type = getattr(msg, "type", "")
            content = msg.content if isinstance(msg.content, str) else json.dumps(msg.content)
            text = str(content).strip()
            if not text:
                continue
            if msg_type == "system":
                system_parts.append(text)
                continue
            role = "assistant" if msg_type == "ai" else "user"
            if converse_msgs and converse_msgs[-1]["role"] == role:
                converse_msgs[-1]["content"].append({"text": text})
            else:
                converse_msgs.append({"role": role, "content": [{"text": text}]})

        if not converse_msgs:
            converse_msgs.append({"role": "user", "content": [{"text": "Continue."}]})
        elif converse_msgs[0]["role"] == "assistant":
            converse_msgs.insert(0, {"role": "user", "content": [{"text": "Continue."}]})

        system_blocks = [{"text": "\n\n".join(system_parts)}] if system_parts else []
        return system_blocks, converse_msgs

    def _call_api(self, system_blocks: list[dict[str, str]], messages: list[dict[str, Any]]) -> str:
        import httpx

        url = f"https://bedrock-runtime.{self.region}.amazonaws.com/model/{quote(self.model_name, safe='')}/converse"
        payload: dict[str, Any] = {
            "messages": messages,
            "inferenceConfig": {
                "maxTokens": 4096,
                "temperature": self.temperature,
            },
        }
        if system_blocks:
            payload["system"] = system_blocks

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_attempts):
            try:
                resp = httpx.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout_s,
                )
                if resp.status_code in (429, 502, 503, 504) and attempt + 1 < self.max_attempts:
                    time.sleep(1.5)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Bedrock HTTP {resp.status_code} for '{self.model_name}': {resp.text[:400]}")
                data = resp.json()
                blocks = (data.get("output") or {}).get("message", {}).get("content") or []
                text_parts = [
                    str(b["text"])
                    for b in blocks
                    if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"].strip()
                ]
                text_out = "\n".join(text_parts).strip()
                if not text_out:
                    if attempt + 1 < self.max_attempts:
                        time.sleep(1.5)
                        continue
                    stop_reason = data.get("stopReason")
                    raise RuntimeError(
                        f"Bedrock returned empty content for '{self.model_name}' (stopReason={stop_reason})"
                    )
                return text_out
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                if attempt + 1 < self.max_attempts:
                    time.sleep(1.5)
                    continue
                raise RuntimeError(f"Bedrock timeout/transport error for '{self.model_name}': {exc}") from exc

        raise RuntimeError(f"Bedrock request failed for '{self.model_name}': {last_exc}")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Optional[list[str]] = None,
        run_manager: Optional[Any] = None,
        **kwargs: Any,
    ) -> ChatResult:
        system_blocks, converse_msgs = self._convert_messages(messages)
        text = self._call_api(system_blocks, converse_msgs)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        schema_hint = _build_compact_schema_hint(schema)

        def _invoke_structured(prompt_val: Any) -> Any:
            if hasattr(prompt_val, "to_messages"):
                lc_msgs = prompt_val.to_messages()
            elif isinstance(prompt_val, list):
                lc_msgs = prompt_val
            else:
                lc_msgs = [HumanMessage(content=str(prompt_val))]

            system_blocks, converse_msgs = self._convert_messages(lc_msgs)
            instruction = (
                "\n\nIMPORTANT OUTPUT REQUIREMENT:\n"
                "Return ONLY a single valid JSON object (no markdown fences, no commentary, no extra text) "
                "matching this JSON structure:\n"
                f"{schema_hint}"
            )
            if converse_msgs and converse_msgs[-1]["role"] == "user":
                converse_msgs[-1] = {
                    **converse_msgs[-1],
                    "content": [*converse_msgs[-1]["content"], {"text": instruction}],
                }
            else:
                converse_msgs.append({"role": "user", "content": [{"text": instruction}]})

            raw_text = self._call_api(system_blocks, converse_msgs)
            parsed = _extract_json_payload(raw_text)
            coerced = _coerce_structured_payload(schema, parsed)
            return schema.model_validate(coerced)

        return RunnableLambda(_invoke_structured)


def resolve_chat_model(
    model_name: Optional[str] = None,
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    temperature: float = 0.2,
) -> Optional[BaseChatModel]:
    """Create a LangChain BaseChatModel from explicit arguments or backend/.env."""
    if _ENV_PATH.exists():
        load_dotenv(dotenv_path=_ENV_PATH, override=True)

    parsed_provider, parsed_model = parse_provider_and_model(provider, model_name)
    if parsed_provider in ("deterministic", "local", "offline") or parsed_model == "deterministic-fallback":
        return None

    raw_provider = (parsed_provider or os.getenv("LLM_PROVIDER") or "").strip().lower()
    if raw_provider in ("aws", "aws_bedrock", "amazon_bedrock", "bedrock_converse"):
        raw_provider = "bedrock"
    explicit_key = (api_key or "").strip()

    if not raw_provider:
        if explicit_key.startswith("sk-or-"):
            raw_provider = "openrouter"
        elif explicit_key.startswith("AIza"):
            raw_provider = "google_genai"
        elif explicit_key.startswith("sk-"):
            raw_provider = "openai"
        elif os.getenv("AWS_BEARER_TOKEN_BEDROCK") or os.getenv("BEDROCK_API_KEY"):
            raw_provider = "bedrock"
        elif os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"):
            raw_provider = "google_genai"
        elif os.getenv("OPENROUTER_API_KEY"):
            raw_provider = "openrouter"
        elif os.getenv("OPENAI_API_KEY"):
            raw_provider = "openai"

    if not raw_provider or raw_provider in ("deterministic", "local", "offline"):
        return None

    try:
        if raw_provider == "bedrock":
            resolved_key = (
                explicit_key
                or os.getenv("AWS_BEARER_TOKEN_BEDROCK")
                or os.getenv("BEDROCK_API_KEY")
                or ""
            ).strip()
            if not resolved_key:
                return None
            resolved_region = (
                os.getenv("BEDROCK_AWS_REGION")
                or os.getenv("AWS_REGION")
                or os.getenv("AWS_DEFAULT_REGION")
                or BEDROCK_DEFAULT_REGION
            ).strip()
            resolved_model = (
                parsed_model
                or os.getenv("LLM_MODEL")
                or os.getenv("BEDROCK_MODEL")
                or BEDROCK_DEFAULT_MODEL
            ).strip()
            if resolved_model in _UNAVAILABLE_MODELS and _WORKING_BEDROCK_MODEL:
                resolved_model = _WORKING_BEDROCK_MODEL
            return _BedrockConverseChatModel(
                model_name=resolved_model,
                api_key=resolved_key,
                region=resolved_region,
                temperature=temperature,
            )

        if raw_provider == "openrouter":
            resolved_key = (explicit_key or os.getenv("OPENROUTER_API_KEY") or "").strip()
            if not resolved_key:
                return None
            resolved_model = (
                parsed_model or os.getenv("LLM_MODEL") or os.getenv("OPENROUTER_MODEL") or "openrouter/free"
            ).strip()
            if resolved_model in _UNAVAILABLE_MODELS and _WORKING_OPENROUTER_MODEL:
                resolved_model = _WORKING_OPENROUTER_MODEL
            return _OpenRouterChatModel(model_name=resolved_model, api_key=resolved_key, temperature=temperature)

        if raw_provider in ("google", "gemini", "google_genai"):
            resolved_key = (explicit_key or os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
            if not resolved_key:
                return None
            resolved_model = (parsed_model or os.getenv("LLM_MODEL") or os.getenv("GEMINI_MODEL") or "gemini-helium").strip()
            if resolved_model in _UNAVAILABLE_MODELS and _WORKING_GOOGLE_MODEL:
                resolved_model = _WORKING_GOOGLE_MODEL
            model_kwargs: dict[str, Any] = {
                "model_provider": "google_genai",
                "api_key": resolved_key,
                "max_retries": 1,
                "timeout": 18,
            }
            if not any(tok in resolved_model.lower() for tok in ("3.5-flash-lite", "3.6-flash")):
                model_kwargs["temperature"] = temperature
            return init_chat_model(resolved_model, **model_kwargs)

        if raw_provider == "openai":
            resolved_key = (explicit_key or os.getenv("OPENAI_API_KEY") or "").strip()
            if not resolved_key:
                return None
            resolved_model = (parsed_model or os.getenv("LLM_MODEL") or os.getenv("OPENAI_MODEL") or "gpt-4o-mini").strip()
            return init_chat_model(
                resolved_model,
                model_provider="openai",
                api_key=resolved_key,
                temperature=temperature,
                max_retries=1,
                timeout=18,
            )

        resolved_model = (parsed_model or os.getenv("LLM_MODEL") or "").strip()
        if not resolved_model:
            return None
        kwargs: dict[str, Any] = {"model_provider": raw_provider, "temperature": temperature}
        if explicit_key:
            kwargs["api_key"] = explicit_key
        return init_chat_model(resolved_model, **kwargs)
    except Exception as exc:
        logger.warning("[AgentSwarm LLM] Failed to initialize provider '%s': %s", raw_provider, exc)
        return None


def invoke_with_model_fallback(
    prompt: ChatPromptTemplate,
    schema: type[BaseModel],
    prompt_input: dict[str, Any],
    *,
    primary_chain: Optional[Any],
    provider: Optional[str] = None,
    model_name: Optional[str] = None,
    api_key: Optional[str] = None,
    temperature: float = 0.2,
    allow_fallback: bool = True,
) -> tuple[Any, Optional[str]]:
    """Invoke a structured-output chain and recover cleanly across 404/503/429/timeout/JSON errors."""
    global _WORKING_BEDROCK_MODEL, _WORKING_GOOGLE_MODEL, _WORKING_OPENROUTER_MODEL
    if primary_chain is None:
        raise RuntimeError("LangChain structured output chain is not configured.")

    eff_provider, eff_model = parse_provider_and_model(provider, model_name)
    if not eff_provider:
        if _ENV_PATH.exists():
            load_dotenv(dotenv_path=_ENV_PATH, override=True)
        env_provider = (os.getenv("LLM_PROVIDER") or "").strip().lower()
        if env_provider in ("google", "gemini"):
            env_provider = "google_genai"
        elif env_provider in ("aws", "aws_bedrock", "amazon_bedrock", "bedrock_converse"):
            env_provider = "bedrock"
        if env_provider:
            eff_provider = env_provider
        elif os.getenv("AWS_BEARER_TOKEN_BEDROCK") or os.getenv("BEDROCK_API_KEY"):
            eff_provider = "bedrock"
        elif os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY"):
            eff_provider = "google_genai"
        elif os.getenv("OPENROUTER_API_KEY"):
            eff_provider = "openrouter"
        elif os.getenv("OPENAI_API_KEY"):
            eff_provider = "openai"

    if eff_provider == "bedrock":
        failed_model = (
            eff_model
            or os.getenv("LLM_MODEL")
            or os.getenv("BEDROCK_MODEL")
            or _WORKING_BEDROCK_MODEL
            or BEDROCK_DEFAULT_MODEL
        ).strip()
    elif eff_provider == "openrouter":
        failed_model = (eff_model or _WORKING_OPENROUTER_MODEL or "openrouter/free").strip()
    else:
        failed_model = (
            eff_model
            or os.getenv("LLM_MODEL")
            or os.getenv("GEMINI_MODEL")
            or _WORKING_GOOGLE_MODEL
            or "gemini-helium"
        ).strip()

    if eff_provider == "bedrock" and failed_model in _UNAVAILABLE_MODELS and _WORKING_BEDROCK_MODEL and _WORKING_BEDROCK_MODEL not in _UNAVAILABLE_MODELS:
        alt_llm = resolve_chat_model(model_name=_WORKING_BEDROCK_MODEL, provider="bedrock", api_key=api_key, temperature=temperature)
        if alt_llm:
            primary_chain = prompt | alt_llm.with_structured_output(schema)
            failed_model = _WORKING_BEDROCK_MODEL
    elif eff_provider == "openrouter" and failed_model in _UNAVAILABLE_MODELS and _WORKING_OPENROUTER_MODEL and _WORKING_OPENROUTER_MODEL not in _UNAVAILABLE_MODELS:
        alt_llm = resolve_chat_model(model_name=_WORKING_OPENROUTER_MODEL, provider="openrouter", api_key=api_key, temperature=temperature)
        if alt_llm:
            primary_chain = prompt | alt_llm.with_structured_output(schema)
            failed_model = _WORKING_OPENROUTER_MODEL
    elif eff_provider == "google_genai" and failed_model in _UNAVAILABLE_MODELS and _WORKING_GOOGLE_MODEL and _WORKING_GOOGLE_MODEL not in _UNAVAILABLE_MODELS:
        alt_llm = resolve_chat_model(model_name=_WORKING_GOOGLE_MODEL, provider="google_genai", api_key=api_key, temperature=temperature)
        if alt_llm:
            primary_chain = prompt | alt_llm.with_structured_output(schema)
            failed_model = _WORKING_GOOGLE_MODEL

    try:
        return primary_chain.invoke(prompt_input), failed_model
    except Exception as exc:
        err_str = str(exc)
        err_low = err_str.lower()
        is_recoverable = isinstance(exc, (ValueError, ValidationError)) or any(
            tok in err_low
            for tok in (
                "404", "not_found", "no longer available", "is not found", "no endpoints found",
                "accessdeniedexception", "not available for this account",
                "provider returned error", "500", "502", "503", "504", "bad gateway", "unavailable",
                "429", "resource_exhausted", "rate limit", "overloaded", "high demand",
                "timed out", "timeout", "readtimeout", "connect", "remoteprotocolerror",
                "could not extract valid json", "validation error", "field required", "invalid json", "empty choices", "empty content",
            )
        )
        if not allow_fallback or not is_recoverable:
            raise

        is_permanently_unavailable = any(
            tok in err_low
            for tok in (
                "404", "not_found", "no longer available", "is not found", "no endpoints found",
                "limit: 0", "accessdeniedexception", "not available for this account",
            )
        )
        if is_permanently_unavailable:
            _UNAVAILABLE_MODELS.add(failed_model)

        if eff_provider == "bedrock":
            pool = [
                "global.amazon.nova-2-lite-v1:0",
                "apac.amazon.nova-pro-v1:0",
                "apac.amazon.nova-lite-v1:0",
            ]
        elif eff_provider == "openrouter":
            pool = [
                *_discover_openrouter_free_models(),
                "google/gemma-3-27b-it:free",
                "meta-llama/llama-3.3-70b-instruct:free",
                "deepseek/deepseek-chat-v3-0324:free",
                "openrouter/free",
            ]
        elif eff_provider == "google_genai":
            suggested = [m for m in re.findall(r"models/([a-zA-Z0-9._-]+)", err_str) if _is_supported_google_chat_model(m)]
            pool = [
                *suggested,
                "gemini-helium",
                "gemini-4-hydrogen",
                "gemini-3.8-flash",
                "gemini-3.6-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.5-flash",
                *_discover_google_models(api_key),
            ]
        else:
            raise

        candidates: list[str] = []
        for cand in pool:
            clean = cand.strip()
            if clean and clean != failed_model and clean not in _UNAVAILABLE_MODELS and clean not in candidates:
                candidates.append(clean)

        tried_models = [failed_model]
        last_exc: Exception = exc
        for cand in candidates[:5]:
            alt_llm = resolve_chat_model(model_name=cand, provider=eff_provider, api_key=api_key, temperature=temperature)
            if not alt_llm:
                continue
            tried_models.append(cand)
            try:
                res = (prompt | alt_llm.with_structured_output(schema)).invoke(prompt_input)
                if eff_provider == "bedrock":
                    _WORKING_BEDROCK_MODEL = cand
                elif eff_provider == "google_genai":
                    _WORKING_GOOGLE_MODEL = cand
                elif eff_provider == "openrouter":
                    _WORKING_OPENROUTER_MODEL = cand
                logger.info("[AgentSwarm LLM] Recovered from '%s' error -> using '%s'", failed_model, cand)
                return res, cand
            except Exception as cand_exc:
                cand_low = str(cand_exc).lower()
                if any(
                    t in cand_low
                    for t in (
                        "404", "not_found", "no longer available", "is not found", "no endpoints found",
                        "limit: 0", "accessdeniedexception", "not available for this account",
                    )
                ):
                    _UNAVAILABLE_MODELS.add(cand)
                last_exc = cand_exc
        raise RuntimeError(f"All AI models failed ({', '.join(tried_models)}): {last_exc}") from last_exc
