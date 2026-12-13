"""Ask DeepSeek to select among verified fares and suggest activities for free days."""
import json
import os
from datetime import date
from urllib.request import Request

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.adapters.live_flights import ProviderError, provider_json


class DayIdea(BaseModel):
    day: date
    activity: str = Field(min_length=1, max_length=180)


class FlightChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pair: int
    ideas: list[DayIdea] = Field(max_length=7)


def ask_deepseek(instructions: str, payload: dict) -> str:
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise ProviderError("MODEL_NOT_CONFIGURED", "服务器尚未配置 DeepSeek，暂时无法使用智能规划。")
    body = dict(model=os.getenv("DEEPSEEK_MODEL") or "deepseek-flash", stream=False,
                thinking={"type": "disabled"}, max_tokens=650, response_format={"type": "json_object"},
                messages=[{"role": "system", "content": instructions}, {"role": "user", "content":
                    json.dumps(payload, ensure_ascii=False)}])
    result = provider_json(Request("https://api.deepseek.com/chat/completions",
                           data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + key,
                           "Content-Type": "application/json"}), "DeepSeek")
    try:
        response = result["choices"][0]
        if response["finish_reason"] != "stop":
            raise ValueError("Incomplete answer")
        content = response["message"]["content"]
        if not isinstance(content, str):
            raise ValueError("Invalid content")
        return content
    except (IndexError, KeyError, TypeError, ValueError):
        raise ProviderError("INVALID_MODEL_RESPONSE", "DeepSeek 未返回完整结果，请重试。", 502) from None


def choose_flights(city: str, candidates: list[dict]) -> FlightChoice:
    instructions = (
        'Choose a practical pair of flights, balancing fare and stops. Return JSON like '
        '{"pair":0,"ideas":[{"day":"2027-01-15","activity":"Explore Central Park"}]}. '
        'Use an offered pair ID and only its free_days. Give at most one short sightseeing suggestion per day. '
        'Never invent flight details, prices, availability, reservations or opening hours.'
    )
    content = ask_deepseek(instructions, {"city": city, "pairs": candidates})
    try:
        choice = FlightChoice.model_validate_json(content)
        if not 0 <= choice.pair < len(candidates):
            raise ValueError("Unknown pair")
        days = [idea.day.isoformat() for idea in choice.ideas]
        if len(days) != len(set(days)) or not set(days).issubset(candidates[choice.pair]["free_days"]):
            raise ValueError("Suggestion outside stay")
        return choice
    except (IndexError, KeyError, TypeError, ValueError, ValidationError):
        raise ProviderError("INVALID_MODEL_PLAN", "The model returned an unusable itinerary. Please retry.", 502) from None
