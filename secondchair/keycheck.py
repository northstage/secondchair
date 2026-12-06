"""One tiny request before a live interview: does the key work and is there credit left?

A one-token Haiku call costs a few thousandths of a cent. Without it, an empty balance only shows up when the first
question is asked, in the middle of the call (Acme, 2026-10-28). The result is a short sentence for the dashboard;
the key itself never appears in it.
"""
from __future__ import annotations

import anthropic

CHECK_MODEL = "claude-haiku-5-5"


async def check_key(api_key: str, base_url: str | None = None, timeout_s: float = 8.0,
                    http_client: anthropic.DefaultAsyncHttpxClient | None = None) -> str | None:
    """None when the key works, else one sentence that says what is wrong."""
    client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url, timeout=timeout_s, max_retries=0,
                                      http_client=http_client)
    try:
        await client.messages.create(model=CHECK_MODEL, max_tokens=1, messages=[{"role": "user", "content": "ok"}])
    except anthropic.AuthenticationError:
        return "The API key was refused. Live answers will not work; prepared answers still do."
    except anthropic.PermissionDeniedError:
        return "The API key has no permission for this model. Live answers will not work."
    except anthropic.RateLimitError:
        return None                          # the key and the credit are fine, the account is only busy
    except anthropic.BadRequestError as exc:
        if "credit balance" in str(exc).lower():
            return "The API credit is used up. Live answers will fail until credit is added; prepared answers still work."
        return "The API refused the check request. Live answers may not work."
    except (anthropic.APIConnectionError, anthropic.APITimeoutError):
        return "The API could not be reached. Live answers need the internet; prepared answers still work."
    except anthropic.APIError:
        return "The API check failed. Live answers may not work."
    finally:
        await client.close()
    return None
