from dotenv import load_dotenv
from graph.graph import app
from document_output import DocumentOutput
from rag_output import RAGOutput

load_dotenv()

if __name__ == "__main__":
    print("Hello Advanced RAG")
    # print(app.invoke(input={"question": "what is agent memory?"}))
    # print(app.invoke(input={"question": "How to make pizza?"}))
    result = app.invoke({
        "question": "How to make pizza?"
    })

    output = RAGOutput(
    question=result["question"],
    generation=result["generation"],
    web_search=result["web_search"],
    documents=[
        DocumentOutput(
            source=doc.metadata.get("source"),
            title=doc.metadata.get("title"),
            content=doc.page_content
        )
        for doc in result["documents"]
        ]
    )

    print(output.model_dump_json(indent=4))
