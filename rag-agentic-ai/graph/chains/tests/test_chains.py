from dotenv import load_dotenv
load_dotenv()

from graph.chains.retrival_grader import GradeDocuments, retrival_grader

from retriver_only import retriver
from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parents[2]
CHROMA_PATH = BASE_DIR / ".chroma"

def test_retrival_grader_answer_yes()->None:
    print("Working directory:", os.getcwd())
    print("Current Python file:", Path(__file__).resolve())
    question= "Agent memory";
    docs = retriver.invoke(question)
    
    print("Retrieved documents:", len(docs))

    doc_text = docs[0].page_content

    res: GradeDocuments = retrival_grader.invoke({"question":question, "documents":doc_text})

    assert res.binary_score.lower() == "yes"

def test_retrival_grader_answer_no()->None:
    question= "How to make pizaa?";
    docs = retriver.invoke(question)
    
    print("Retrieved documents:", len(docs))

    doc_text = docs[0].page_content

    res: GradeDocuments = retrival_grader.invoke({"question":question, "documents":doc_text})

    assert res.binary_score.lower() == "no"