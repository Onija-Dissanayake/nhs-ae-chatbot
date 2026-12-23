import glob
import os
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_ollama import OllamaEmbeddings
from langchain_postgres import PGVector

# Read the database addresses from the .env file
load_dotenv()

engine = create_engine(os.environ["DATABASE_URL"])
embeddings = OllamaEmbeddings(model="nomic-embed-text")

# A&E data
files = glob.glob("docs/data/*.csv")
df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)

# CSV column name -> database column name
columns = {
    "Period": "month",
    "Org Code": "trust_code",
    "Org name": "trust_name",
    "Parent Org": "region",
    "A&E attendances Type 1": "attendances",
    "Attendances over 4hrs Type 1": "waited_over_4hrs",
    "Emergency admissions via A&E - Type 1": "type1_emergency_admissions",
    "A&E attendances Type 2": "type2_attendances",
    "Attendances over 4hrs Type 2": "type2_waited_over_4hrs",
    "Emergency admissions via A&E - Type 2": "type2_emergency_admissions",
    # Type 3 is every other A&E department, such as urgent treatment centres
    "A&E attendances Other A&E Department": "type3_attendances",
    "Attendances over 4hrs Other Department": "type3_waited_over_4hrs",
    "Emergency admissions via A&E - Other A&E department": "type3_emergency_admissions",
    # Over 12 hours from the decision to admit (DTA) to getting a bed.
    # Not from arrival, and not split by A&E type.
    "Patients who have waited 12+ hrs from DTA to admission": "waited_12hrs_for_bed",
}

# All A&E types together, including booked appointments.
# This is how NHS England works out the 4 hour target figure.
all_attendances = df.filter(like="A&E attendances").sum(axis=1)
all_waited_over_4hrs = df.filter(like="Attendances over 4hrs").sum(axis=1)

df = df[list(columns)].rename(columns=columns)
df["all_attendances"] = all_attendances
df["all_waited_over_4hrs"] = all_waited_over_4hrs

# Remove TOTAL rows. Check trust_code, because February's TOTAL row
# has a normal month in the Period column.
df = df[df["trust_code"] != "TOTAL"]
df = df[df["month"].str.startswith("MSitAE-", na=False)]

df["month"] = df["month"].str.replace("MSitAE-", "")
df["month"] = pd.to_datetime(df["month"], format="%B-%Y").dt.date

# Some files have a space after the region name
df["region"] = df["region"].str.strip()

df.to_sql("ae_data", engine, if_exists="replace", index=False)

# Trust sites
sites = pd.read_csv("docs/lookups/ets.csv", header=None, usecols=[0, 1, 14])
sites.columns = ["site_code", "site_name", "trust_code"]
sites.to_sql("ets", engine, if_exists="replace", index=False)

print(f"Loaded {len(df)} rows into ae_data and {len(sites)} rows into ets")

#Vector db storing
docs = []

for path in glob.glob("docs/policies/*.pdf"):
    docs += PyPDFLoader(path).load()

for path in glob.glob("docs/policies/*.txt"):
    docs += TextLoader(path, encoding="utf-8").load()

text_splitter = RecursiveCharacterTextSplitter(chunk_size=300, chunk_overlap=50)
chunks = text_splitter.split_documents(docs)

print(f"Split {len(docs)} pages into {len(chunks)} chunks")

# Store the chunks. pre_delete_collection clears the old ones first,
# so running this file again doesn't save everything twice.
vector_store = PGVector(
    embeddings=embeddings,
    collection_name="policies",
    connection=os.environ["VECTOR_DATABASE_URL"],
    pre_delete_collection=True,
)

# Add 50 at a time, because Ollama can fail if it gets too many at once
for i in range(0, len(chunks), 50):
    vector_store.add_documents(chunks[i:i + 50])

print(f"Stored {len(chunks)} chunks in the vector database")
