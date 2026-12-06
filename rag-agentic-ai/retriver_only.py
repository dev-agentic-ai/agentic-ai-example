from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CHROMA_PATH = BASE_DIR / ".chroma"

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings



retriver = Chroma(
    collection_name='rag_chroma',
     persist_directory=str(CHROMA_PATH),
     embedding_function=OpenAIEmbeddings()
).as_retriever(
        search_kwargs={"k": 4}
)