from functools import lru_cache
from langsmith.wrappers import wrap_openai
from openai import APIError, AsyncOpenAI, OpenAI, RateLimitError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

import config


@lru_cache(maxsize=1)
def get_llm_client() -> OpenAI:
    client = OpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL)
    return wrap_openai(client)


@lru_cache(maxsize=1)
def get_async_llm_client() -> AsyncOpenAI:
    client = AsyncOpenAI(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL)
    return wrap_openai(client)


llm_retry = retry(
    retry=retry_if_exception_type((RateLimitError, APIError)),
    wait=wait_exponential(multiplier=2, min=3, max=45),
    stop=stop_after_attempt(config.LLM_MAX_RETRIES),
    reraise=True,
)