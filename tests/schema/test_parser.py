import pytest

from schema.parser import ParseError, parse_response


def test_valid_json_object():
    obj = parse_response('{"type": "plan", "data": {}}')
    assert obj == {"type": "plan", "data": {}}


def test_empty_string_rejected():
    with pytest.raises(ParseError, match="empty"):
        parse_response("")


def test_whitespace_only_rejected():
    with pytest.raises(ParseError, match="empty"):
        parse_response("   \n  ")


def test_invalid_json_rejected():
    with pytest.raises(ParseError, match="invalid JSON"):
        parse_response("{not json")


def test_non_object_json_rejected():
    with pytest.raises(ParseError, match="must be a JSON object"):
        parse_response("[1, 2, 3]")


def test_strips_surrounding_whitespace():
    obj = parse_response('  \n{"type": "final"}\n  ')
    assert obj == {"type": "final"}
