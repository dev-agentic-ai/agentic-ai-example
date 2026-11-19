from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv()

# You can use gemini-3.8-flash or gemini-3.5-flash-lite
llm = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite")

response = llm.invoke("hi there.")
print(response.content)