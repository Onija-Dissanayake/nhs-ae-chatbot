from fastapi import FastAPI
from pydantic import BaseModel

from main import find_route

app = FastAPI(title="NHS A&E chatbot")


# What the user has to send
class Question(BaseModel):
    question: str


# Check the API is running
@app.get("/status")
def status():
    return {"status": "ok"}


# Send a question, get an answer
@app.post("/ask")
def ask(body: Question):
    return {"answer": find_route(body.question)}
