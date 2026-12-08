"""Claude Haiku 5.5 via LangChain (same setup as the HRGA services)."""
from functools import lru_cache

from langchain_anthropic import ChatAnthropic

from ..config import get_settings


def llm_available() -> bool:
    return bool(get_settings().anthropic_api_key)


@lru_cache
def get_llm(effort: str | None = None) -> ChatAnthropic:
    s = get_settings()
    if not s.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY belum di-set di backend/.env")
    # Claude Haiku 5.5 rejects non-default sampling params (temperature/top_p); depth is set with `effort`.
    return ChatAnthropic(model=s.llm_model, api_key=s.anthropic_api_key, max_tokens=8000,
                         effort=effort or s.llm_effort, max_retries=3)
