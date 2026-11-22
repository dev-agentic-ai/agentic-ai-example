from typing import TypedDict, Annotated

from dotenv import load_dotenv

from langchain_core.messages import BaseMessage, HumanMessage, AIMessage
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages

load_dotenv()

from chains import generate_chain, reflection_chain


class Message_Graph(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]

REFLECT = 'reflect'
GENERATE = 'generate'

MESSAGES = 'messages'

def generate_node(state:Message_Graph):
    return {MESSAGES: [generate_chain.invoke({MESSAGES: state[MESSAGES]})]}

def reflect_node(state:Message_Graph):

    # Map previous AI output to HumanMessage so Gemini sees a user turn at the end
    cls_map = {"ai": HumanMessage, "human": AIMessage}
    
    # Keep the first user message as-is, swap the rest
    translated = [state[MESSAGES][0]] + [
        cls_map[msg.type](content=msg.content)
        for msg in state[MESSAGES][1:]
    ]
    res =  {MESSAGES: [generate_chain.invoke({MESSAGES: translated})]}

    # return {MESSAGES:[HumanMessage(content=res.messages[-1].content)]}
    return {MESSAGES: [HumanMessage(content=res["messages"][-1].content)]}



def should_continue(state: Message_Graph):
    if len(state['messages']) > 6:
        return END

    return REFLECT

builder = StateGraph(state_schema=Message_Graph)

builder.add_node(GENERATE, generate_node)
builder.add_node(REFLECT, reflect_node)

builder.set_entry_point(GENERATE)

builder.add_conditional_edges(GENERATE, should_continue, path_map={END:END, REFLECT:REFLECT})

builder.add_edge(REFLECT, GENERATE)


graph = builder.compile()

# print(graph.get_graph().draw_mermaid())


# graph.get_graph().print_ascii()


if __name__=='__main__':
    print('Hello LangGraph')

    inputs = {
        "messages": [
            HumanMessage(
                content="""Make this tweet better:"
                                    @LangChainAI
            — newly Tool Calling feature is seriously underrated.

            After a long wait, it's  here- making the implementation of agents across different models with function calling - super easy.

            Made a video covering their newest blog post

                                  """
            )
        ]
    }
    response = graph.invoke(inputs)
    print(response)