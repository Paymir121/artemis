from llm.prompts import COMPRESS_SYSTEM, FILE_REQUEST_SYSTEM, PLAN_SYSTEM


def test_plan_system_allows_read_only_for_review_questions():
    assert "READ-only is valid" in PLAN_SYSTEM
    assert "Empty steps ONLY for greetings" in PLAN_SYSTEM
    assert "A READ of a missing file is skipped" in PLAN_SYSTEM
    assert "A plan with only READ steps accomplishes nothing — READ is only for gathering context" not in PLAN_SYSTEM


def test_file_request_prefers_source_for_reviews():
    assert "what to improve" in FILE_REQUEST_SYSTEM
    assert "implementation source files" in FILE_REQUEST_SYSTEM


def test_compress_keeps_read_findings():
    assert "one line per file actually read" in COMPRESS_SYSTEM
    assert "Do not drop successful read operations" in COMPRESS_SYSTEM
    assert "not findings" in COMPRESS_SYSTEM
