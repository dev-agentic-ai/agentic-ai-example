from dotenv import load_dotenv
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_unstructured import UnstructuredLoader
from langchain_community.document_loaders import WebBaseLoader
from langchain_openai import OpenAIEmbeddings

from langchain_chroma import Chroma
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CHROMA_PATH = BASE_DIR / ".chroma"

load_dotenv()

urls = [
    "https://raw.githubusercontent.com/lilianweng/lilianweng.github.io/master/posts/2023-06-23-agent/index.html",
    "https://raw.githubusercontent.com/lilianweng/lilianweng.github.io/master/posts/2023-03-15-prompt-engineering/index.html",
    "https://raw.githubusercontent.com/lilianweng/lilianweng.github.io/master/posts/2023-10-25-adv-attack-llm/index.html",
]
# docs = [
#     UnstructuredLoader(
#         web_url=url, chunking_strategy="basic", max_characters=1000000
#     ).load()
#     for url in urls
# ]

docs = [WebBaseLoader(web_paths=urls).load()]


docs_list = [item for sublist in docs for item in sublist]

text_splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
    chunk_size=250, chunk_overlap=0
)

doc_splits = text_splitter.split_documents(documents=docs_list)

#   Store vector data in chroma database.

# vectorstore = Chroma.from_documents(
#     documents=doc_splits,
#     collection_name='rag_chroma',
#     embedding=OpenAIEmbeddings(),
#     persist_directory=str(CHROMA_PATH),
#     )

# print(vectorstore._collection.count())

# results = vectorstore.similarity_search("Agent memory", k=4)

# retriver = Chroma(
#     collection_name='rag_chroma',
#      persist_directory=str(CHROMA_PATH),
#      embedding_function=OpenAIEmbeddings()
# ).as_retriever(
#         search_kwargs={"k": 4}
# )

# print(results)

