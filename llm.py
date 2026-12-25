"""Talks to the AI model and makes sure what comes back has the right shape."""
import os
from typing import Optional

from openai import BadRequestError, OpenAI, OpenAIError, RateLimitError
from pydantic import BaseModel, ValidationError

# Groq accepts the same request format as OpenAI, so we use the OpenAI SDK and
# just point it at Groq's address.
client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.environ.get("GROQ_API_KEY", "missing"),
    timeout=30,
)

# Groq retires models over time, so names are a setting. If the first model has
# hit its rate limit, we try the next one.
MODELS = os.environ.get("GROQ_MODELS", "openai/gpt-oss-120b,qwen/qwen3.6-27b").split(",")


class Movie(BaseModel):
    title: str
    year: Optional[int] = None
    genre: str = ""
    reason: str = ""


class LLMReply(BaseModel):
    reply: str
    movies: list[Movie] = []


class LLMError(Exception):
    """Carries a message that is safe to show the user."""

    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def ask(messages, schema=LLMReply):
    """Send the messages to the AI and return a reply that fits `schema`.

    LLM output is never guaranteed, so Pydantic checks every reply. If it
    doesn't fit, we ask once more before giving up.
    """
    for model in MODELS:
        for _attempt in range(2):
            try:
                response = client.chat.completions.create(
                    model=model.strip(),
                    messages=messages,
                    response_format={"type": "json_object"},
                )
                return schema.model_validate_json(
                    response.choices[0].message.content or "")
            except (ValidationError, BadRequestError):
                continue            # malformed answer: try again
            except RateLimitError:
                break               # this model is busy: move to the next one
            except OpenAIError as error:
                print("LLM request failed:", type(error).__name__)
                raise LLMError("CineBot couldn't reach its AI model. Check the "
                               "GROQ_API_KEY and try again.") from error
        else:
            raise LLMError("CineBot got a garbled answer. Please try again.")
    raise LLMError("CineBot is getting a lot of requests right now. "
                   "Try again in a minute.", status=429)
