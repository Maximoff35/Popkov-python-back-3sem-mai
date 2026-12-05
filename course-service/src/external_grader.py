"""Mock external grading service."""

import asyncio

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="External Grader")


class GradeRequest(BaseModel):
    """Solution content sent for grading."""

    content: str = Field(min_length=1)


class GradeResponse(BaseModel):
    """The mock grader's automatic score."""

    score: int = Field(ge=0, le=100)


@app.post("/grade", response_model=GradeResponse)
async def grade_solution(body: GradeRequest) -> GradeResponse:
    """Simulate an asynchronous solution evaluation."""

    await asyncio.sleep(0.2)

    # Deterministic imitation, not real code evaluation.
    score = min(100, len(body.content.split()) * 5)

    return GradeResponse(score=score)
