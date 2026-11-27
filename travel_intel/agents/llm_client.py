"""
Shared LLM Helper for Phase 5 Agents:
Groq (`openai/gpt-oss-20b`) primary -> Gemini (`gemini-3.5-flash-lite`) fallback.
Zero local model overhead; clean JSON extraction and retry suppression.
"""

import json
import logging
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage

from travel_intel.config import get_settings

logger = logging.getLogger("travel_intel.agents.llm")


def invoke_agent_llm(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.1,
) -> tuple[Optional[str], str]:
    """Invokes Groq primary or Gemini fallback; returns (text, provider_tag)."""
    settings = get_settings()

    if settings.has_groq:
        try:
            from langchain_groq import ChatGroq

            llm = ChatGroq(
                model="openai/gpt-oss-20b",
                api_key=settings.groq_api_key,
                temperature=temperature,
                max_retries=0,
            )
            res = llm.invoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
            )
            text = str(res.content).strip()
            if text:
                return text, "groq:openai/gpt-oss-20b"
        except Exception as exc:
            logger.warning("Groq agent call failed: %s", exc)

    if settings.has_gemini:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model="gemini-3.5-flash-lite",
                google_api_key=settings.effective_gemini_key,
                temperature=temperature,
                max_retries=0,
            )
            res = llm.invoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
            ).content
            text = (
                "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in res).strip()
                if isinstance(res, list)
                else str(res).strip()
            )
            if text:
                return text, "gemini:gemini-3.5-flash-lite"
        except Exception as exc:
            logger.warning("Gemini agent call failed: %s", exc)

    return None, "deterministic_fallback"


def parse_json_object(raw: Optional[str]) -> Optional[dict]:
    """Safely extracts a top-level JSON object from an LLM text response."""
    if not raw:
        return None
    s, e = raw.find("{"), raw.rfind("}")
    if s == -1 or e <= s:
        return None
    try:
        obj = json.loads(raw[s : e + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None
