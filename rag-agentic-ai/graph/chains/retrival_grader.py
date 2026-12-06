from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field
from langchain_openai import ChatOpenAI


llm = ChatOpenAI(model="gpt-6-luna")


class GradeDocuments(BaseModel):
    """Binary check for relevence check on retrived docuements."""

    binary_score:str = Field("Documents are relevent to questions, 'Yes' or 'No')")


structured_llm_grader = llm.with_structured_output(GradeDocuments)

system = """ you are a grader assessing relevence of a retrived documents to a users question \n 
        If document containing keyword(s) or sematic meaning related to question, grade it as relevence.\n
        Give binary score 'Yes' or 'No' score to indicate the documents is relvent to the users question.

        """

chat_prompt = ChatPromptTemplate.from_messages(
    [
        ("system", system),
        ("human", "Retrived documents: \n\n {documents} \n\n User question: {question}"),
    ]
)

retrival_grader = chat_prompt | structured_llm_grader