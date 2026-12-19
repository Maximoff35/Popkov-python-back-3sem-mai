"""Test the grader directly without an HTTP server."""

import pytest

from src.external_grader import GradeRequest, grade_solution


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("single", 5),
        ("one  two\nthree\tfour", 20),
        ("word " * 21, 100),
    ],
)
async def test_score_by_word_count(content, expected):
    result = await grade_solution(GradeRequest(content=content))
    assert result.score == expected
