from typing import List
from document_output import DocumentOutput
from pydantic import BaseModel, Field, field_validator, model_validator

class RAGOutput(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    generation: str = Field(min_length=1)
    web_search: bool = False
    documents: list[DocumentOutput] = Field(default_factory=list)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value):
        if not value.strip():
            raise ValueError("Question cannot be empty")

        return value.strip()

    @model_validator(mode="after")
    def validate_response(self):
        if self.web_search and not self.documents:
            raise ValueError(
                "Web search was triggered but no documents were returned"
            )

        return self
