import os
from typing import Literal

import pandas as pd
from dotenv import load_dotenv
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

# To use another Ollama model, change MODEL in the .env file
model_name = os.getenv("MODEL", "qwen3:8b")
llm = ChatOllama(model=model_name, temperature=0, reasoning=False)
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

- sql: asks for A&E figures for a named trust, hospital or region, or asks to compare or rank trusts, hospitals or regions. This includes whether a named one met the 4 hour target. The only figures are attendances, 4 hour waits, 12 hour waits for a bed, and emergency admissions.
- documents: everything else. If you are not sure, choose documents.

Examples:
Question: Which trust had the most attendances in May 2026?
Source: sql

Question: Compare Bristol and Oxford in June 2026
Source: sql

Question: How close is York to the 95% target?
Source: sql

Question: Has the NHS met the 4 hour target?
Source: documents

Question: What does decision to admit mean?
Source: documents

Question: How many nurses work in Leeds?
Source: documents

Question: I have a bad cough
Source: documents

Question: {question}"""
)

route = llm.with_structured_output(RouteQuery)

route_chain = routing_prompt | route


# SQL answers
# Turns the question into SQL, runs it and explains the results
Notes = """
Notes:
- Each row is one NHS trust for one month. Figures are per trust, not per hospital.
- trust_name is in capitals. Match it with ILIKE and %, e.g. trust_name ILIKE '%barts%'.
- region looks like 'NHS ENGLAND LONDON'. Match it with ILIKE and %.
- month is a DATE, the first day of the month, e.g. '2026-03-01'. Sort by month, never by month name.
- attendances is Type 1 A&E attendances only.
- waited_over_4hrs is Type 1 patients who waited over 4 hours from arrival.
- waited_12hrs_for_bed is patients who waited over 12 hours from the decision to admit until getting a bed, NOT from arrival. It covers all A&E types.
- type1_emergency_admissions is emergency admissions from Type 1 A&E.
- type2_attendances, type2_waited_over_4hrs and type2_emergency_admissions are the same figures for Type 2 (single specialty A&E, e.g. eyes or dental).
- type3_attendances, type3_waited_over_4hrs and type3_emergency_admissions are the same figures for Type 3 (all other A&E departments, e.g. urgent treatment centres and minor injuries units).
- all_attendances and all_waited_over_4hrs cover all A&E types together, including booked appointments. Only these can be used for the 4 hour target.
- ets lists hospital sites. ets.trust_code links each site to its trust in ae_data.

Rules:
- "Long waits" means waited_over_4hrs, unless the question mentions 12 hours or waiting for a bed.
- Use the Type 1 columns, attendances and waited_over_4hrs, unless the question mentions all types, Type 2, Type 3 or patients seen within 4 hours.
- For "within 4 hours", use 100.0 * (all_attendances - all_waited_over_4hrs) / NULLIF(all_attendances, 0).
- Never add the type columns together. Use the all_ columns.
- If the question names a trust, hospital or region, always filter by it.
- Only if the question says England or the NHS and names no trust, hospital or region, add up every trust into one figure.
- When checking for > 0, use the attendances column for the same type, e.g. type2_attendances > 0 for Type 2.
- London, Midlands, South East, South West, North West, East of England, and North East and Yorkshire are regions. Match them with region, not trust_name, and use SUM with GROUP BY region.
- Never add waited_over_4hrs and waited_12hrs_for_bed together. They overlap.
- Never divide waited_12hrs_for_bed by another column.
- Select only the columns needed to answer the question.
- When using SUM, name the result after the column, e.g. SUM(attendances) AS attendances.
- Name percentages pct_over_4hrs for Type 1, or all_pct_within_4hrs for all types.
- For one month, do not use SUM or GROUP BY for trusts, because each trust has one row.
- For regions, or totals over several months, use SUM with GROUP BY.
- For "most" or "highest", use ORDER BY ... DESC NULLS LAST LIMIT 1.
- For changes over time, use ORDER BY month.
- If a name has an apostrophe, double it inside the SQL, e.g. ILIKE '%king''s college%'.
- Match names like Barts or Birmingham with trust_name ILIKE '%name%', not with region or ets.
- Only if the question has the word "Hospital" in a name, find its trust with trust_code IN (SELECT trust_code FROM ets WHERE site_name ILIKE 'royal free hospital') AND attendances > 0. Use the full site name with no %. Never JOIN ets.
- If the question gives a year but no month, use the whole year, e.g. month BETWEEN '2026-01-01' AND '2026-12-01'.
- If the question gives no month and no year, use month = (SELECT MAX(month) FROM ae_data).
- Always include month in the SELECT when the question is about one month.
- Work out any total, average or percentage in the SQL.
- The tables only cover A&E attendances, waits and emergency admissions. For anything else, e.g. ambulances, staff or costs, return only: SELECT 'This data is not available' AS message;

Examples:
Question: Which trust had the most attendances in May 2026?
SELECT trust_name, attendances FROM ae_data WHERE month = '2026-05-01' ORDER BY attendances DESC NULLS LAST LIMIT 1;

Question: Which trust had the highest percentage of 4 hour waits in May 2026?
SELECT trust_name, ROUND(100.0 * waited_over_4hrs / NULLIF(attendances, 0), 1) AS pct_over_4hrs FROM ae_data WHERE month = '2026-05-01' ORDER BY pct_over_4hrs DESC NULLS LAST LIMIT 1;

Question: What percentage of Leeds patients at all A&E types were seen within 4 hours in May 2026?
SELECT trust_name, month, ROUND(100.0 * (all_attendances - all_waited_over_4hrs) / NULLIF(all_attendances, 0), 1) AS all_pct_within_4hrs FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%leeds%' AND all_attendances > 0;

Question: Did Bristol meet the 4 hour target in May 2026?
SELECT trust_name, month, ROUND(100.0 * (all_attendances - all_waited_over_4hrs) / NULLIF(all_attendances, 0), 1) AS all_pct_within_4hrs FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%bristol%' AND all_attendances > 0;

Question: How close is York to the 95% target?
SELECT trust_name, month, ROUND(100.0 * (all_attendances - all_waited_over_4hrs) / NULLIF(all_attendances, 0), 1) AS all_pct_within_4hrs FROM ae_data WHERE month = (SELECT MAX(month) FROM ae_data) AND trust_name ILIKE '%york%' AND all_attendances > 0;

Question: What percentage of patients in England were seen within 4 hours in May 2026?
SELECT 'England' AS area, month, ROUND(100.0 * (SUM(all_attendances) - SUM(all_waited_over_4hrs)) / NULLIF(SUM(all_attendances), 0), 1) AS all_pct_within_4hrs FROM ae_data WHERE month = '2026-05-01' GROUP BY month;

Question: How many Type 2 attendances did Sheffield have in May 2026?
SELECT trust_name, month, type2_attendances FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%sheffield%' AND type2_attendances > 0;

Question: What percentage of Midlands patients were seen within 4 hours in June 2026?
SELECT region, month, ROUND(100.0 * (SUM(all_attendances) - SUM(all_waited_over_4hrs)) / NULLIF(SUM(all_attendances), 0), 1) AS all_pct_within_4hrs FROM ae_data WHERE month = '2026-06-01' AND region ILIKE '%midlands%' GROUP BY region, month;

Question: Which region had the most 4 hour waits in 2026?
SELECT region, SUM(waited_over_4hrs) AS waited_over_4hrs FROM ae_data WHERE month BETWEEN '2026-01-01' AND '2026-12-01' GROUP BY region ORDER BY SUM(waited_over_4hrs) DESC NULLS LAST LIMIT 1;

Question: How many long waits did Leeds have in May 2026?
SELECT trust_name, month, waited_over_4hrs FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%leeds%' AND attendances > 0;

Question: Compare Leeds and Sheffield in May 2026
SELECT trust_name, month, attendances, waited_over_4hrs, waited_12hrs_for_bed FROM ae_data WHERE month = '2026-05-01' AND attendances > 0 AND (trust_name ILIKE '%leeds%' OR trust_name ILIKE '%sheffield%');

Question: How many attendances did Royal Free Hospital have?
SELECT trust_name, month, attendances FROM ae_data WHERE trust_code IN (SELECT trust_code FROM ets WHERE site_name ILIKE 'royal free hospital') AND attendances > 0 AND month = (SELECT MAX(month) FROM ae_data);

"""

sql_prompt = ChatPromptTemplate.from_template(
    """Write one PostgreSQL SELECT query that answers the question.
Return only the SQL, no markdown.
    
{schema}
{notes}

Question: {question}""")

sql_chain = sql_prompt | llm | StrOutputParser()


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
    "waited_12hrs_for_bed": "patients who waited over 12 hours for a bed after the decision to admit",
}


def run_sql(sql):
    sql = sql.replace("```sql", "").replace("```", "").strip()

    if not sql.lower().startswith("select"):
        raise ValueError("Only SELECT queries are allowed")

    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn)


llm_prompt = ChatPromptTemplate.from_template(
    """
        answer in plain English using only these results

        Rules:
        - Use only numbers that appear in the results. Never add up or calculate numbers yourself.
        - Do not write a summary or say who did better or worse overall.
        - Hospital figures are listed under the name of the trust that runs them, so the names may not match the question. Give the figures for every trust in the results.
        - Only if the results are an empty table, say: No data was found.
        - If the results say the data is not available, say only that.
        - Write numbers with commas and no decimals, e.g. 13,660. Percentages keep one decimal.
        - Every answer must give the figure, the trust or region name from the results, and the date. Write the date as the month name and year. If the results have no month, use the month or year in the question, and never make one up.
        - For most, least, highest or lowest, give the number as well as the name.
        - The column names in the results say what each figure means and which A&E type it covers. Use that wording, and always say the A&E type.
        - Write percentages with a % sign.

        Question: {question}
        SQL: {sql}
        Results:{rows}
    
    """
)

result_sql_chain = llm_prompt | llm | StrOutputParser()


def ask_sql(question):

    # Generating the SQL query
    try:
        sql = sql_chain.invoke({
            "schema": db.get_table_info(),
            "notes": Notes,
            "question": question,
        })
        print(sql)
        rows = run_sql(sql)

    except (pd.errors.DatabaseError, ValueError) as e:
        print("SQL error:", e)
        return "Sorry, I couldn't answer that. Please try asking it another way."
    except Exception as e:
        print("Error:", e)
        return "Something went wrong. Please try again."

    # Not in the database, so try the documents
    if rows.astype(str).eq("This data is not available").any(axis=None):
        return ask_document(question)

    # Show dates like March 2026
    if "month" in rows.columns:
        rows["month"] = pd.to_datetime(rows["month"]).dt.strftime("%B %Y")

    results = rows.rename(columns=labels).to_string(index=False)
    if "month" not in rows.columns:
        results += "\nThere is no month here. The figures cover the whole period in the question."

    # Getting the answer
    answer = result_sql_chain.invoke({
        "question": question,
        "sql": sql,
        "rows": results,
    })

    if "all_pct_within_4hrs" in rows.columns and len(rows) > 0:
        answer += "\n\nThe NHS standard is 95% within 4 hours."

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
- I can give the percentage of patients a trust saw within 4 hours, but I don't judge whether it met the target.
- My documents are the NHS England A&E definitions guide (2019), the waiting times sections of the Handbook to the NHS Constitution (2025), and a National Audit Office report on patient flow through hospitals (2026).
- For figures, I search a database. For targets, rights and definitions, I search the documents and show which ones I used.
- I don't cover other NHS policies, staff, costs or medical advice.
- I use the {model_name} AI model, running on the user's own computer, so I can make mistakes. If someone asks whether they can trust my numbers: they come from official NHS England data, but important figures should be checked against the original source.
- I don't remember earlier questions, so each question should be complete, with the trust and month.
- Example questions: "How many long waits did Barts have in March 2026?" and "What is the 4 hour target?"
"""

document_prompt = ChatPromptTemplate.from_template(
    """Answer the question in plain English, using only the information below.

Rules:
- For questions about you, your figures or what you can do, use only the "About you" part.
- Give the general rule first, before any special cases such as ambulances.
- The 4 hour target means that 95% of patients should be admitted, transferred or discharged within 4 hours of arriving. Describe it this way.
- If the user needs help with a health problem that they or someone they know has now, say only: NOT FOUND
- Questions about how patients or clinics are counted, targets, rights or costs are not medical. Answer them from the text.
- If the information does not answer the question, say only: NOT FOUND
- Use one to three short sentences.
- Never use your own knowledge or guess.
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

