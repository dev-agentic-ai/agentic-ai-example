from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from langchain_google_genai import ChatGoogleGenerativeAI

import os
from dotenv import load_dotenv

load_dotenv()


reflection_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are viral twetter influencer grading a tweet. Generate crtique and recommendations for the user tweet."
            "Always provide detailed recommendations, including requests for length, virality, style, etc",

        ),
        MessagesPlaceholder(variable_name="messages"),
    ]
)


generation_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are twetter influencer assistant tasked with writing excellent tweeter post."
            " Generate the best tweeter post possible for the user's request."
            " If the user provides critique, respond with revised version of your previous attempts.",


        ),
        MessagesPlaceholder(variable_name="messages"),
    ]
)



gemini_model  = os.environ['GEMINI_MODEL']
llm = ChatGoogleGenerativeAI(model=gemini_model)

generate_chain = generation_prompt | llm

reflection_chain = reflection_prompt | llm

