from typing import List
from pydantic import BaseModel, Field


class Reflexion(BaseModel):
    missing: str = Field(description="Critique of what is missing.")
    superfluous: str = Field(description="Critique of what is superfluous.")



class AnswerQuestion(BaseModel):
    """Answer the Question"""

    answer: str = Field(description="~250 words detailed answer to the question.")
    reflexion: Reflexion = Field(description="Your reflexion on the initial answer.")
    search_queries: List[str] = Field(
        description="1-3 search queries for researching improvements to address the critique of your answer."
        )


class ReviseAnswer(AnswerQuestion):
    reference: List[str] = Field(description="Citation motivating your updated answer.")

