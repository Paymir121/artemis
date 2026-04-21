import json


class ParseError(Exception):
    pass


def parse_response(raw: str) -> dict:
    raw = raw.strip()
    if not raw:
        raise ParseError("empty response")
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ParseError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ParseError("response must be a JSON object")
    return obj
