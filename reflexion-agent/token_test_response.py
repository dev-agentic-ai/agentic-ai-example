from pydantic import BaseModel, Field


class TokenTestResponse(BaseModel):
    status: str = Field(description="Whether the token test succeeded")
    message: str = Field(description="A short confirmation message")
    success: bool = Field(description="Whether the test was successful")