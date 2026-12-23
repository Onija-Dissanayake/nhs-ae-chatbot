# NHS A&E chatbot

Ask questions about A&E waiting times in England in plain English. The chatbot finds the answer in NHS England's monthly figures or in official documents, and runs entirely on your own computer.

This is a student project, not an official NHS service. For medical help call 111, or 999 in an emergency.

![The chatbot answering two questions](docs/screenshot.jpg)

## What it can answer

| Question | Where the answer comes from |
|---|---|
| How many long waits did Barts have in March 2026? | The database |
| What percentage of Barts patients at all A&E types were seen within 4 hours in March 2026? | The database |
| When does the 4 hour clock start? | The documents |
| Did Leeds meet the 4 hour target in June 2026? | The database, with the 95% standard next to it |
| What data do you use? | A short introduction the chatbot has about itself |
| How many nurses work in Barts? | It says it couldn't find that |

## How it works

```text
Streamlit page → FastAPI → router
                             ├─ figures          → writes a query, runs it, explains the result
                             │                     (not in the database? tries the documents)
                             └─ everything else  → finds the closest text, answers from it, shows the documents searched
                                                   (no answer there? says so, and points to 111 or 999)
```

| Part | Tool |
|---|---|
| Language model | qwen3:8b, running locally in Ollama |
| Document search | nomic-embed-text and pgvector |
| Database | PostgreSQL |
| Code | Python, LangChain, FastAPI, Streamlit |

## Testing

[TEST_REPORT.md](TEST_REPORT.md) shows the questions I tested, the wrong answers I found, why they happened and what fixed them. It also explains why I went from five routes to two.

## Run it yourself

You need Python 3.13, [Ollama](https://ollama.com), and PostgreSQL with the [pgvector](https://github.com/pgvector/pgvector) extension. On a Mac, [Postgres.app](https://postgresapp.com) includes it. These commands are for Mac or Linux.

**1. Install the packages**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**2. Download the models**

```bash
ollama pull qwen3:8b
ollama pull nomic-embed-text
```

**3. Create the database and your settings file**

```bash
createdb nhs
cp .env.example .env
```

Then open `.env` and replace `your_username` with your PostgreSQL username.

**4. Add the audit report**

It isn't in this repo because of its copyright. Download [the National Audit Office report](https://www.nao.org.uk/wp-content/uploads/2026/09/Managing-the-flow-of-patients-through-hospital-from-AE.pdf) and save it as `docs/policies/nao_patient_flow_report.pdf`. Without it, the chatbot can't answer questions about why waits happen or how the NHS is doing overall.

**5. Load the data**

```bash
python load.py
```

**6. Start the API, then the page in a second terminal**

```bash
uvicorn api:app
```

```bash
source .venv/bin/activate
streamlit run app.py
```

Open http://localhost:8501. The first answer can take around 20 seconds.

## Files

| File | What it does |
|---|---|
| `load.py` | Loads the CSVs and documents into PostgreSQL |
| `main.py` | The chatbot: router, SQL and document answers |
| `api.py` | The API, with `/ask` and `/status` |
| `app.py` | The chat page |

## Limits

- Figures are for whole trusts, not single hospitals, and cover January to November 2026.
- Figures are for Type 1 A&E (major A&E departments) unless you ask for Type 2, Type 3 or all types.
- For the 4 hour target, it shows the trust's figure next to the 95% standard, and leaves the comparison to you.
- Ask one thing at a time. If a question needs both the figures and the documents, it may only answer one part.
- Each question is answered separately, so follow-ups like "what about April?" don't work.
- It is a small local model and can still make mistakes.
- It is meant to run on your own computer. Before sharing it online, it would need a read-only database user.

## Data sources

Contains information from NHS England, licenced under the current version of the [Open Government Licence](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

- [A&E attendances and emergency admissions](https://www.england.nhs.uk/statistics/statistical-work-areas/ae-waiting-times-and-activity/), NHS England
- [NHS trust sites](https://digital.nhs.uk/services/organisation-data-service/data-search-and-export/csv-downloads/other-nhs-organisations) (`ets.csv`), NHS England
- [A&E definitions guide, version 4.0](https://www.england.nhs.uk/statistics/wp-content/uploads/sites/2/2019/07/AE-Attendances-Emergency-Definitions-v4.0-final-July-2019.pdf), July 2019
- [Handbook to the NHS Constitution](https://www.gov.uk/government/publications/supplements-to-the-nhs-constitution-for-england/the-handbook-to-the-nhs-constitution-for-england), waiting times sections only, GOV.UK
- [Managing the flow of patients through hospital from A&E](https://www.nao.org.uk/wp-content/uploads/2026/09/Managing-the-flow-of-patients-through-hospital-from-AE.pdf), National Audit Office (not included here)
