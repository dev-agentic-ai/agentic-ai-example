from typing import Literal

from dotenv import load_dotenv

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import START, END, MessagesState, StateGraph


from actor_agent import firs_responder,revisor
from tool_executor import execute_tool

MAX_ITERATIONS = 1
load_dotenv()

def draft_node(state: MessagesState):
    """Draft the initial Response"""
    response = firs_responder.invoke({'messages':state['messages']})
    return {"messages": [ response ]}


def revise_node(state: MessagesState):
    "Revise the answer based on tool results."

    response = revisor.invoke({'messages':state['messages']})   
    return {"messages": [ response ]}


def event_loop(state: MessagesState) -> Literal["execute_tool", "__end__" ]:
    """Determine whether to continue or end based on iteration count"""
    count_tool_call_visit = sum(
        isinstance(item, ToolMessage) for item in state['messages']
    )

    if count_tool_call_visit> MAX_ITERATIONS:
        return END

    return EXECUTE_TOOL_NODE




builder = StateGraph(MessagesState)

DRAFT_NODE = "DRAFT_NODE"
REVISE_NODE = "REVISE_NODE"
EXECUTE_TOOL_NODE = "execute_tool"

builder.add_node(DRAFT_NODE, draft_node)
builder.add_node(REVISE_NODE, revise_node)
builder.add_node(EXECUTE_TOOL_NODE, execute_tool)

builder.set_entry_point(DRAFT_NODE)
builder.add_edge(DRAFT_NODE, EXECUTE_TOOL_NODE)


builder.add_edge(EXECUTE_TOOL_NODE,REVISE_NODE)

builder.add_conditional_edges(REVISE_NODE, event_loop, path_map={EXECUTE_TOOL_NODE, END})



graph = builder.compile();

print(graph.get_graph().draw_mermaid())

if __name__ == "__main__":
    result = graph.invoke({
        "messages": [
            ("user", "What is LangGraph and how does it work?")
        ]
    })

    print(result["messages"][-1].content)

