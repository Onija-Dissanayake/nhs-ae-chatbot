import os
from typing import Literal

import pandas as pd
from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_community.utilities import SQLDatabase
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_postgres import PGVector
from pydantic import BaseModel
from sqlalchemy import create_engine, text


# Setup
# Loads the models and connects to the database (read-only)
load_dotenv()

# To use another model, change MODEL in the .env file
# Names starting with "claude" use Anthropic's API, all others use Ollama
model_name = os.getenv("MODEL", "qwen3:8b")

if model_name.startswith("claude"):
    llm = ChatAnthropic(model=model_name, max_tokens=16000)
    model_location = "running on Anthropic's servers"
else:
    llm = ChatOllama(model=model_name, temperature=0, reasoning=False)
    model_location = "running on the user's own computer"

embeddings = OllamaEmbeddings(model="nomic-embed-text")

engine = create_engine(
    os.environ["DATABASE_URL"],
    connect_args={"options": "-c default_transaction_read_only=on"},
)

vector_engine = create_engine(
    os.environ["VECTOR_DATABASE_URL"],
    connect_args={"options": "-c default_transaction_read_only=on"},
)

db = SQLDatabase(engine, include_tables=["ae_data", "ets"])

vector_store = PGVector(
    embeddings=embeddings,
    collection_name="policies",
    connection=vector_engine,
    create_extension=False,
)

retriever = vector_store.as_retriever(search_kwargs={"k": 6})


# Routing
# Decides which source should answer the question
class RouteQuery(BaseModel):
    """Route a user question to the right source."""
    datasource: Literal["sql", "documents"]


routing_prompt = ChatPromptTemplate.from_template(
    """Choose where to send the user's question.

- sql: asks for A&E figures for England or a named trust, hospital, town or region. This includes comparing or ranking them, whether a named one met the 4 hour target, and whether one is getting better or worse. If the question also asks about a rule, still choose sql. The only figures are attendances, 4 hour waits, 12 hour waits for a bed, and emergency admissions.
- documents: everything else, including rules, definitions, reasons, health problems, other NHS figures such as staff numbers, and questions about you. If you are not sure, choose documents.

Question: {question}"""
)

route = llm.with_structured_output(RouteQuery, method="json_schema")

route_chain = routing_prompt | route


# SQL answers
# Turns the question into SQL, runs it and explains the results
Notes = """
About the data:
- ae_data has one row per NHS trust per month. Figures are per trust, not per hospital.
- month is the first day of the month, e.g. '2026-03-01'.
- trust_name and region are in capitals, e.g. 'NHS ENGLAND LONDON'. Match them with ILIKE and %.
- The regions are London, Midlands, South East, South West, North West, East of England, and North East and Yorkshire.
- attendances and waited_over_4hrs are Type 1 A&E only. The type2_ and type3_ columns are the same figures for Type 2 and Type 3.
- all_attendances and all_waited_over_4hrs cover every A&E type, including booked appointments. They are not the sum of the other columns.
- waited_12hrs_for_bed counts from the decision to admit, not from arrival, and covers all A&E types. These patients can also be in waited_over_4hrs, so never add the two or turn this into a percentage.
- ets lists the sites each trust runs, linked by trust_code. Never join it, because it repeats rows.

Choosing the figures:
- Use Type 1 unless the question asks for another type, all types, or the 4 hour target.
- "Long waits" means waited_over_4hrs, unless the question mentions 12 hours or waiting for a bed.
- The 4 hour target, or patients seen within 4 hours, always uses the all_ columns.
- With no month or year, use the latest month. With only a year, use the whole year. For better or worse, show every month in order.
- Leave out trusts with no attendances for that A&E type.
- Do all the maths in the SQL.

Finding the right trust:
- If the place is part of a trust's name, match trust_name.
- If it is a hospital, or a town that is not in its trust's name, use the A&E trust with the most sites matching it, as in the last example.

Writing the query:
- Start with SELECT, never WITH. If you need a second query, put it inside the first one.
- Always select trust_name or region, and month if there is only one month per row. Then select only the figures needed.
- Keep the original column names, even after SUM. Name percentages pct_over_4hrs for Type 1, or all_pct_within_4hrs for all types.
- With all_pct_within_4hrs, also select met_95_standard, worked out from the exact numbers and not the rounded percentage, as in the examples.
- If the tables don't cover the question, e.g. ambulances, staff or costs, set available to false and leave sql empty.

Examples:
Question: Did Bristol meet the 4 hour target in May 2026?
SELECT trust_name, month, ROUND(100.0 * (all_attendances - all_waited_over_4hrs) / NULLIF(all_attendances, 0), 1) AS all_pct_within_4hrs, all_waited_over_4hrs <= 0.05 * all_attendances AS met_95_standard FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%bristol%' AND all_attendances > 0;

Question: What percentage of patients in England were seen within 4 hours in May 2026?
SELECT 'England' AS area, month, ROUND(100.0 * (SUM(all_attendances) - SUM(all_waited_over_4hrs)) / NULLIF(SUM(all_attendances), 0), 1) AS all_pct_within_4hrs, SUM(all_waited_over_4hrs) <= 0.05 * SUM(all_attendances) AS met_95_standard FROM ae_data WHERE month = '2026-05-01' GROUP BY month;

Question: Which region had the most 4 hour waits in 2026?
SELECT region, SUM(waited_over_4hrs) AS waited_over_4hrs FROM ae_data WHERE month BETWEEN '2026-01-01' AND '2026-12-01' GROUP BY region ORDER BY SUM(waited_over_4hrs) DESC NULLS LAST LIMIT 1;

Question: How many attendances did Royal Free Hospital have?
SELECT trust_name, month, attendances FROM ae_data WHERE month = (SELECT MAX(month) FROM ae_data) AND trust_code = (SELECT trust_code FROM ets WHERE site_name ILIKE '%royal free hospital%' AND trust_code IN (SELECT trust_code FROM ae_data WHERE attendances > 0) GROUP BY trust_code ORDER BY COUNT(*) DESC LIMIT 1);

"""

sql_prompt = ChatPromptTemplate.from_template(
    """Write one PostgreSQL SELECT query that answers the question.

{schema}
{notes}

Question: {question}""")


class SQLQuery(BaseModel):
    """One PostgreSQL SELECT query, if the tables can answer the question."""
    available: bool
    sql: str


sql_chain = sql_prompt | llm.with_structured_output(SQLQuery, method="json_schema")


# Clear names for the columns, so the model describes each figure correctly
labels = {
    "attendances": "Type 1 A&E attendances",
    "waited_over_4hrs": "Type 1 A&E patients who waited over 4 hours from arrival",
    "pct_over_4hrs": "% of Type 1 A&E patients who waited over 4 hours from arrival",
    "type1_emergency_admissions": "emergency admissions from Type 1 A&E",
    "type2_attendances": "Type 2 A&E attendances",
    "type2_waited_over_4hrs": "Type 2 A&E patients who waited over 4 hours from arrival",
    "type2_emergency_admissions": "emergency admissions from Type 2 A&E",
    "type3_attendances": "Type 3 A&E attendances",
    "type3_waited_over_4hrs": "Type 3 A&E patients who waited over 4 hours from arrival",
    "type3_emergency_admissions": "emergency admissions from Type 3 A&E",
    "all_attendances": "attendances at all A&E types",
    "all_waited_over_4hrs": "patients at all A&E types who waited over 4 hours from arrival",
    "all_pct_within_4hrs": "% of patients at all A&E types seen within 4 hours",
    "met_95_standard": "met the 95% standard",
    "waited_12hrs_for_bed": "patients at all A&E types who waited over 12 hours for a bed after the decision to admit",
}


def run_sql(sql):
    sql = sql.replace("```sql", "").replace("```", "").strip()

    if not sql.lower().startswith("select"):
        raise ValueError("Only SELECT queries are allowed")

    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn)


llm_prompt = ChatPromptTemplate.from_template(
    """Answer the question in plain English, using only these results.

- Use only numbers that appear in the results. Never do your own maths.
- Give each figure with its trust or region name, its month and year, and its A&E type. The column names say what each figure means.
- If the results have no month, use the month or year in the question.
- Give the figures for every trust in the results. A hospital's figures are listed under the trust that runs it, so the name may not match the question.
- The NHS standard is for 95% of patients at all A&E types to be seen within 4 hours. When the results give that percentage, mention the standard and say whether each figure meets it, using the True or False in the results, because the percentage is rounded. Don't write True or False in the answer. Never compare the standard with Type 1 figures or with patients who waited over 4 hours.
- If the question also asks something the results can't answer, say which part. Otherwise keep it short, and don't comment on what the results leave out.
- If the results are empty, say only: No data was found.
- Write numbers with commas and no decimals, and percentages with one decimal and a % sign.

Question: {question}
SQL: {sql}
Results:
{rows}
"""
)

result_sql_chain = llm_prompt | llm | StrOutputParser()


def ask_sql(question):

    # Generating the SQL query
    try:
        query = sql_chain.invoke({
            "schema": db.get_table_info(),
            "notes": Notes,
            "question": question,
        })

        # Not in the database, so try the documents
        if not query.available:
            return ask_document(question)

        sql = query.sql
        print(sql)
        rows = run_sql(sql)

    except (pd.errors.DatabaseError, ValueError) as e:
        print("SQL error:", e)
        return "Sorry, I couldn't answer that. Please try asking it another way."
    except Exception as e:
        print("Error:", e)
        return "Something went wrong. Please try again."

    # Show dates like March 2026
    if "month" in rows.columns:
        rows["month"] = pd.to_datetime(rows["month"]).dt.strftime("%B %Y")

    results = rows.rename(columns=labels).to_string(index=False)

    # Getting the answer
    answer = result_sql_chain.invoke({
        "question": question,
        "sql": sql,
        "rows": results,
    })

    if "trust_name" in rows.columns and len(rows) > 0:
        answer += "\n\nFigures are for the whole trust, not one hospital."

    return answer


# Document answers
# Finds the closest text in the documents and answers from it.
# The introduction is always included, so it can answer questions about itself
introduction = f"""
- I am a chatbot that answers questions about A&E waiting times in England. One student built me as a project. I am not an official NHS service.
- My purpose is to make NHS A&E figures and rules easier to find and understand.
- I use two kinds of information: figures and documents.
- My figures come from NHS England's monthly A&E data, January to November 2026. They cover attendances, waits over 4 hours, waits over 12 hours for a bed, and emergency admissions. They are for whole trusts, not single hospitals.
- I give figures for Type 1 A&E (major A&E departments) unless you ask for Type 2, Type 3 or all types. The 4 hour target is measured across all types.
- I can give the percentage of patients a trust saw within 4 hours, and say whether that met the 95% standard.
- My documents are the NHS England A&E definitions guide (2019), the waiting times sections of the Handbook to the NHS Constitution (2025), and a National Audit Office report on patient flow through hospitals (2026).
- For figures, I search a database. For targets, rights and definitions, I search the documents and show which ones I used.
- I don't cover other NHS policies, staff, costs or medical advice.
- I use the {model_name} AI model, {model_location}, so I can make mistakes. If someone asks whether they can trust my numbers: they come from official NHS England data, but important figures should be checked against the original source.
- I don't remember earlier questions, so each question should be complete, with the trust and month.
- Example questions: "How many long waits did Barts have in March 2026?" and "What is the 4 hour target?"
"""

document_prompt = ChatPromptTemplate.from_template(
    """Answer the question in plain English, using only the information below.

- Never use your own knowledge or guess.
- If the information does not answer the question, say only: NOT FOUND
- If the user needs help with a health problem that they or someone they know has now, say only: NOT FOUND
- For greetings and questions about you, use only the "About you" part.
- Use one to three short sentences, and give the general rule before any special cases.
- If you give a target or figure, say which year it is for if the text says so.

About you:
{introduction}

Text from the documents:
{context}

Question: {question}"""
)

document_chain = document_prompt | llm | StrOutputParser()


def ask_document(question):
    try:
        results = retriever.invoke(question)
        context = "\n\n".join(doc.page_content for doc in results)
        answer = document_chain.invoke({
            "introduction": introduction,
            "context": context,
            "question": question,
        })
    except Exception as e:
        print("Error:", e)
        return "Something went wrong. Please try again."

    if "NOT FOUND" in answer:
        return "I couldn't find that in my documents. For medical help call 111, or 999 in an emergency."

    # The files the chunks came from, without repeats
    sources = sorted({doc.metadata["source"].split("/")[-1] for doc in results})
    return answer + "\n\nDocuments searched: " + ", ".join(sources)


# Finding the answer
# Sends the question to the right function above
def find_route(question):
    # Too short to be a real question
    if len(question.strip()) < 3:
        return "Please type a full question, like: How many long waits did Barts have in March 2026?"

    result = route_chain.invoke({"question": question})
    print("Route:", result.datasource)

    if result.datasource == "sql":
        return ask_sql(question)

    return ask_document(question)


# Running in the terminal
# Keeps asking for questions until you type q
if __name__ == "__main__":
    while True:
        question = input("Ask a question (or q to quit): ")
        if question.lower() == "q":
            break
        print(find_route(question))

