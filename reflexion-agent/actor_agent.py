import datetime

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage

from langchain_core.output_parsers.openai_tools import (
    JsonOutputToolsParser,
    PydanticToolsParser,
)

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
# from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
import os
load_dotenv()


from schema.schemas import AnswerQuestion, ReviseAnswer

# llm = ChatGoogleGenerativeAI(model=os.environ['GEMINI_MODEL'])
llm = ChatOpenAI( model="gpt-6-luna")

parser = JsonOutputToolsParser(return_id=True)

parser_pydantic = PydanticToolsParser(tools=[AnswerQuestion])
   

actor_prompt_template = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """You are expert researcher. 
            Current time: {time}

            1. {first_instruction}
            2. Reflect and critique your answer. Be severe to maximize improvement. 
            3. Recommend search queries to research information and improve your answer.
            """,
        ),
        MessagesPlaceholder(variable_name="messages"),
    ]
).partial(
    time=lambda: datetime.datetime.now().isoformat()
)


first_responder_prompt_template = actor_prompt_template.partial(
    first_instruction = "Provide a detailed ~250 word answer."
)

firs_responder = first_responder_prompt_template | llm.bind_tools(
    tools=[AnswerQuestion], tool_choice="AnswerQuestion"
)

revise_instruction = """Revise your previous anser using the new information.
        - You should use the previous critiue to add importent information to your answer.
        - You must include numerical citations in your revised answer to ensure it can be verified.
        - Add a "References" section to the bottom of your answer (Which do not count towards the word limit). 
        In form of: 
            - [1] https://example.com
            - [2] https://example.com
        - You should use previous to remove the superfluous from your answer and make sure it is not more than 250 words.
"""


revisor  =  actor_prompt_template.partial(first_instruction = revise_instruction
                                          ) | llm.bind_tools(tools=[ReviseAnswer], tool_choice="ReviseAnswer")
if __name__=="__main__":
    human_message = HumanMessage(
        content="Write about AI-powered SOC / autonomous soc problem domain,"
        " list startups that do that and raised capital."
    )

    chain = (
        first_responder_prompt_template
        | llm.bind_tools(tools=[AnswerQuestion], tool_choice="AnswerQuestion")
        | parser_pydantic
    )


    # res = chain.invoke(input={"messages": [human_message]})

    # print(res)