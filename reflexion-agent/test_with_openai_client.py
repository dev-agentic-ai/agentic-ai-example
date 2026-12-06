
from dotenv import load_dotenv
from pydantic import BaseModel, Field

from langchain_openai import ChatOpenAI
from langchain_core.prompts import ChatPromptTemplate

load_dotenv()


# 1. Pydantic schema
class TokenTestResponse(BaseModel):
    status: str = Field(description="Test status")
    message: str = Field(description="Confirmation message")
    success: bool = Field(description="Whether test succeeded")


# 2. Initialize model
llm = ChatOpenAI(
    model="gpt-4o-mini",
    temperature=0
)


# 3. Structured output
# structured_llm = llm.with_structured_output(schema=TokenTestResponse)
structured_llm = llm.with_structured_output(TokenTestResponse)


# 4. Create prompt
prompt = ChatPromptTemplate.from_messages([
    ("system", "You are a helpful assistant. Return structured output."),
    ("human", "{query}")
])


# 5. Create LCEL chain
chain = prompt | structured_llm


# 6. Invoke chain
result = chain.invoke({
    "query": "Confirm that the free token test was successful."
})


# 7. Print result
print(result)
print(result.status)
print(result.message)
print(result.success)

print(result.model_dump_json(indent=2))
