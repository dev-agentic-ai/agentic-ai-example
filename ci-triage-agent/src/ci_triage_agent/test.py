import os
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
if not api_key:
    raise RuntimeError("Missing GEMINI_API_KEY (or GOOGLE_API_KEY) in environment or .env file.")

# Quick smoke test
llm = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")
print(llm.invoke("Reply with OK if connected.").content)