from openai import OpenAI
from dotenv import load_dotenv
from token_test_response import TokenTestResponse

from pydantic import BaseModel, Field

load_dotenv()
client = OpenAI()

# Test with a model from the lightweight complimentary pool
response = client.responses.parse(
    model="gpt-4o-mini",
    input="Reply with 'Free token test successful' and nothing else.",
    text_format=TokenTestResponse

)
# Get validated Pydantic object
result = response.output_parsed

print("Structured Output:", result)

print("Status:", result.status)
print("Message:", result.message)
print("Success:", result.success)