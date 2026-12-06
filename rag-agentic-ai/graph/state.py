from typing import List, TypedDict


class GraphState(TypedDict):
    """
    Represents state of our graph.

    Attributes: 
        question: question
        generation: LLM generation
        web_search: whether to add search or not, it will be bool flag
        documents: list of documents
    """

    question: str
    generation: str
    web_search: bool
    documents: List[str]

