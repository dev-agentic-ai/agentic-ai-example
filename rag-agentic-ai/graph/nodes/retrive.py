from typing import Dict, Any
from graph.state import GraphState
from retriver_only import retriver


def retrive(state:GraphState):
    print("--Retrive--")
    question = state["question"]
    documents = retriver.invoke(question)
    return {"documents": documents, "question":question}