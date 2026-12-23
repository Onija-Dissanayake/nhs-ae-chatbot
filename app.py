import requests
import streamlit as st

API_URL = "http://127.0.0.1:8000/ask"


# Send the question to the API and return the answer
def get_answer(question):
    try:
        response = requests.post(API_URL, json={"question": question}, timeout=60)
        response.raise_for_status()
        return response.json()["answer"]
    except requests.exceptions.ConnectionError:
        return "I can't reach the API. Check that it's running."
    except requests.exceptions.Timeout:
        return "That took too long. Please try again."
    except requests.exceptions.RequestException:
        return "Something went wrong. Please try again."


st.set_page_config(page_title="NHS A&E chatbot", page_icon="🏥")

# Styling only
st.markdown(
    """
    <style>
    .block-container { max-width: 720px; padding-top: 3.5rem; }
    h1 { font-size: 1.9rem !important; font-weight: 650 !important; letter-spacing: -0.02em; }
    [data-testid="stChatMessageAvatarUser"],
    [data-testid="stChatMessageAvatarAssistant"] { display: none; }
    [data-testid="stChatMessage"] {
        width: fit-content; max-width: 88%; padding: 0.75rem 1.1rem;
        border-radius: 18px; background: #F4F6F6;
    }
    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
        margin-left: auto; background: #0F766E;
    }
    [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) p { color: #FFFFFF; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("NHS A&E chatbot")
st.caption(
    "Ask a full question each time, including the trust and month. "
    "Student project, not an official NHS service. "
    "For medical help call 111, or 999 in an emergency."
)

# Keep the messages on screen
if "messages" not in st.session_state:
    st.session_state.messages = []

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["text"])

question = st.chat_input("Ask about A&E waits, targets or definitions")

if question:
    st.session_state.messages.append({"role": "user", "text": question})
    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            answer = get_answer(question)
        st.markdown(answer)
    st.session_state.messages.append({"role": "assistant", "text": answer})
