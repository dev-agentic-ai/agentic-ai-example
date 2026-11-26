import os
from dotenv import load_dotenv

from langchain_tavily import TavilySearch
from langchain_core.tools import StructuredTool

from langgraph.prebuilt import ToolNode

from schema.schemas import AnswerQuestion, ReviseAnswer

load_dotenv()


tavily_tool = TavilySearch(
    max_results=3
)

def run_queries(search_queries:list[str], **kwargs):
    """Run the generated queries"""
    return tavily_tool.batch([{"query":query} for query in search_queries])


execute_tool = ToolNode([
    StructuredTool.from_function(run_queries, name=AnswerQuestion.__name__),
        StructuredTool.from_function(run_queries, name=ReviseAnswer.__name__)

])

tool_node = ToolNode(
    [
        StructuredTool.from_function(
            func=run_queries,
            name=AnswerQuestion.__name__,
            description=AnswerQuestion.__doc__,
            args_schema=AnswerQuestion,  # Forces LangChain to validate against search_queries: List[str]
        ),
        StructuredTool.from_function(
            func=run_queries,
            name=ReviseAnswer.__name__,
            description=ReviseAnswer.__doc__,
            args_schema=ReviseAnswer,
        ),
    ]
)
# result = search.invoke({
#     "query": "What is LangChain?"
# })

# print(result)