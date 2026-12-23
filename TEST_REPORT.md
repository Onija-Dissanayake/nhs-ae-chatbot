# Testing the NHS A&E chatbot

This chatbot turns a question into SQL, runs it on a PostgreSQL database, and writes the answer in plain English. It can also answer questions about targets and definitions from three NHS documents. This report shows the questions I tested, what went wrong, why, and what fixed it.

- **Model:** I built and first tested it with qwen3:8b, running locally in Ollama at temperature 0. I later switched to Claude Sonnet 5.5 (see "Switching from qwen to Claude Sonnet"). Results before that section are from qwen.
- **Data:** NHS England monthly A&E files, January to November 2026
- **Tested:** 22 and 23 December 2026

The sections are in the order I built things, so some early ones describe parts I later replaced.

The main lesson: **the data was right every time. The mistakes came from the SQL the model wrote, or from how it described the results.**

## Summary

| # | Question | Before | After |
|---|---|---|---|
| 1 | Which trust had the most long waits in March 2026? | Wrong total | Correct |
| 2 | What were the long waits in December 2030? | Correct, but wordy | Correct |
| 3 | How did Barts do in March 2026? | Correct | Correct |
| 4 | What were the waits at Birmingham Children's Hospital? | Crashed | Answers, with one extra trust |
| 5 | What's the average ambulance response time in London? | Made up | Says it is not available |
| 6 | What's the attendance of Northwick Park Hospital? | No data found | Correct |
| 7 | Compare Barts and Birmingham in March 2026 | Wrong figures | Correct |

## The questions in detail

### 1. Which trust had the most long waits in March 2026?

**Before:** the first version of the prompt wrote this SQL:

```sql
SUM(waited_over_4hrs + waited_12hrs_for_bed)
```

It picked University Hospitals Birmingham, with a total of 15,171.

**Why it was wrong:** the two columns overlap. Someone who waits 12 hours for a bed has usually been in A&E for over 4 hours too, so many people were counted twice. The prompt didn't explain the columns, so the model guessed what "long waits" meant.

**Fix:** describe each column in the prompt, define "long waits", and tell the model never to add the two together.

**After:** University Hospitals Birmingham NHS Foundation Trust, with 13,660 Type 1 A&E patients who waited over 4 hours.

### 2. What were the long waits in December 2030?

**Before:** "There were no long waits (over 4 hours) in December 2030, based on the data provided. The results show an empty DataFrame, meaning no records were found for that month."

**Why it could mislead:** "there were no long waits" is not the same as "there is no data".

**Fix:** tell the model exactly what to say when the results are empty.

**After:** "No data was found."

### 3. How did Barts do in March 2026?

**Before and after:** 26,064 attendances, 10,076 waits over 4 hours, and 1,207 waits over 12 hours for a bed. All correct.

**What changed:** the answer now also says what each figure means, and that it covers the whole trust.

### 4. What were the waits at Birmingham Children's Hospital?

**Before:** it crashed with `syntax error at or near "s"`.

**Why:** there were two problems.

1. The apostrophe in "Children's". SQL uses `'` to mark the start and end of text, so the query broke in the middle of the name.
2. The A&E figures are stored by trust, not by hospital, so searching for the hospital's name would have found nothing.

**Fix:** double any apostrophe (`children''s`), and look the hospital up in the NHS sites table to find its trust.

**After:** Birmingham Women's and Children's NHS Foundation Trust, November 2026: 2,391 waits over 4 hours, and 3 waits over 12 hours for a bed.

**Still not perfect:** it also lists Oxford University Hospitals, because the sites table has an entry for Birmingham Children's Hospital under that trust too.

### 5. What's the average ambulance response time in London?

**Before:** "The average ambulance response time in London is approximately 9,833 minutes."

**Why it was wrong:** there is no ambulance data in the database. The model averaged A&E attendances instead and called the result minutes. This was the most worrying mistake, because it sounded confident.

**Fix:** list what the data covers, and tell the model to say so when a question is about anything else.

**After:** "This data is not available."

### 6. What's the attendance of Northwick Park Hospital?

**Before:** "The attendance data for Northwick Park Hospital is not available in the provided results."

**Why it was wrong:** there were two problems.

1. Northwick Park is a hospital, and the figures are stored under its trust, London North West University Healthcare.
2. The question gave no month, so the model guessed April 2026.

**Fix:** use the sites table to find the trust, and use the latest month when none is given.

**After:** 15,798 in November 2026, for the whole trust.

### 7. Compare Barts and Birmingham in March 2026

**Before:** it said Barts had 1,207 Type 1 emergency admissions and 0 people waiting over 4 hours.

**Why it was wrong:** the SQL was right, but the model never saw all of the results. pandas shortens wide tables when they are turned into text, so the middle columns were replaced with `...`:

```text
                 trust_name  ...  waited_12hrs_for_bed
5    BARTS HEALTH NHS TRUST  ...                  1207
```

The model put the 1,207 bed waits under the wrong heading and made up the zeros.

**Fix:** pass the results with `rows.to_string(index=False)`, which keeps every column.

**A second problem:** with all the columns visible, the model added up the Birmingham trusts itself and got 51,170 attendances. The real total is 51,230. Language models are not reliable at arithmetic, so the prompt now says all totals must be worked out in the SQL.

**After (March 2026):**

| Trust | Attendances | Over 4 hours | Over 12 hours for a bed |
|---|---|---|---|
| Barts Health | 26,064 | 10,076 | 1,207 |
| University Hospitals Birmingham | 34,602 | 13,660 | 1,511 |
| Sandwell and West Birmingham | 11,478 | 4,899 | 612 |
| Birmingham Women's and Children's | 5,150 | 1,206 | 2 |

## Extra checks

A new rule can break something that used to work. One draft of the hospital rule made the model search for "Barts" as a hospital, so questions 3 and 7 stopped working until the rule was tightened. These three extra questions were tested on the final version too:

| Question | Result |
|---|---|
| Which trust had the highest percentage of 4 hour waits in November 2026? | North Tees and Hartlepool, 63.9%. Correct |
| How did 4 hour waits at Barts change month by month? | All 11 months correct |
| How many attendances did the Birmingham trusts have in total in March 2026? | 51,230. Correct |

## Giving the model examples

The prompts don't only list rules. They also show the model example questions with the right answer next to them. This is called few-shot prompting.

| Prompt | Examples | What they show |
|---|---|---|
| Writing SQL | 12 | A question and the correct query |
| Choosing the route | 7 | A question and the correct source |

### Why rules were not enough

**Question:** How many long waits did Barts have in March 2026?

**Before:** the query failed, and the chatbot said "Sorry, I couldn't answer that."

```sql
SELECT trust_name, SUM(waited_over_4hrs) AS total_long_waits
FROM ae_data
WHERE month = '2026-03-01' AND trust_name ILIKE '%barts%' AND attendances > 0;
```

**Why it was wrong:** `SUM` can't be used next to `trust_name` without a `GROUP BY`. It wasn't needed either, because each trust has one row per month. The prompt already had a rule saying not to use `SUM` for one month, but the model didn't follow it.

**Fix:** add one example with the same kind of question, using a different trust and month:

```text
Question: How many long waits did Leeds have in May 2026?
SELECT trust_name, month, waited_over_4hrs FROM ae_data WHERE month = '2026-05-01' AND trust_name ILIKE '%leeds%' AND attendances > 0;
```

**After:** the query works and returns 10,076, which is correct.

It also worked on a question that is not in the examples. "How many attendances did Sheffield have in July 2026?" returned both Sheffield trusts, with 9,475 and 4,669.

### What to watch for

- **Use different names from the test questions.** The example uses Leeds in May, not Barts in March, so the model has to learn the pattern and can't copy the answer.
- **Examples can cause new mistakes.** Every new one means testing the old questions again. After adding this one, the queries for all ten earlier questions still returned the right data.

## Questions that need both the figures and the documents

Some questions need two sources. "Did Barts meet the 4 hour target in March 2026?" needs the target, which is in the documents, and the Barts figure, which is in the database.

The obvious design is to get both and let the model write one answer. I tested that and decided against it.

### What happened when the model did both at once

The figures were right each time, and so was the 95% target. The problem was how the model put them together:

| Question | What the model said | Problem |
|---|---|---|
| Did Barts meet the 4 hour target in March 2026? | "...38.7% of Type 1 A&E patients waited over four hours, which is above the 95% target." | 38.7% is not above 95%, and the two numbers measure opposite things |
| How far is Sheffield from the 95% standard? | "...50.5% of Type 1 A&E patients waiting over 4 hours, which is below the 95% standard..." | Same mistake, and it never says how far |
| Did Leeds meet the 4 hour target in June 2026? | "...36.7% of patients waiting over 4 hours, which means they did not meet the four-hour target." | Reads well, but judges Leeds on Type 1 patients only |

### Why it went wrong

1. **The numbers are opposites.** The target is for 95% of patients to be seen *within* 4 hours. The database figure is the share who waited *over* 4 hours. For Barts, 38.7% over means 61.3% within.
2. **They cover different patients.** The target is measured across all types of A&E. At this point the database only had Type 1 attendances. So even with the maths right, it couldn't show whether a trust met the target.

The second problem couldn't be fixed with a better prompt, because the data needed for a fair comparison wasn't in the database. I added it later (see "Adding the other A&E types"), but the first problem is still a reason not to let the model compare.

### What I did first

I added a route called `both`. It explained the target from the documents, then suggested a question to ask for the figure. It never compared the two. I later replaced it (see "From five routes to two").

**Question:** Did Barts meet the 4 hour target in March 2026?

> The four-hour target is the proportion of patients who must wait four hours to be admitted, transferred or discharged from arrival at A&E. It is known as the four-hour target. The target is for 95% of attendances.
>
> Sources: nao_patient_flow_report.pdf, nhs_constitution_handbook.txt
>
> For the figures, try asking: What percentage of Barts patients at all A&E types were seen within 4 hours in March 2026?

**Asking the suggested question:**

> BARTS HEALTH NHS TRUST, March 2026, 75.9% of patients at all A&E types seen within 4 hours.
>
> Figures are for the whole trust, not one hospital.

The figure is correct: 34,557 out of 45,558.

**The downside:** the user has to ask twice, and doesn't get a yes or no. I chose that over a confident answer that could be wrong.

### Checking the router

Adding this route broke some questions that used to work. An early version sent "Is England hitting the 4 hour target?" here, when the documents can answer it alone. Adding examples to the prompt fixed that, and that version sent all 28 test questions to the right place. For example:

| Question | Route |
|---|---|
| Did Barts meet the 4 hour target in March 2026? | both |
| Is England hitting the 4 hour target? | documents |
| What percentage of Barts patients waited over 4 hours in March 2026? | sql |
| How many nurses work in Barts? | not_available |

## Questions about the chatbot itself

**Question:** What data do you use to make these assumptions?

**Before:** "I can't answer that. For medical help call 111, or 999 in an emergency."

**Why it was a problem:** this is a fair question, but the chatbot only knew about its figures and documents. Nothing told it what it was, so the router treated the question as something it couldn't answer. Broad requests, like "give me a summary of NHS policies", were refused in the same way.

**Why I didn't just let the model answer:** it would have to guess, and could make up its sources.

**Fix:** I wrote a short introduction covering what the chatbot is, its purpose, its data, its documents and its limits. At first a new route, `about`, sent these questions to the model with only that introduction to answer from. The introduction is still used, but the route has since been replaced.

**After:**

| Question | Answer |
|---|---|
| What data do you use to make these assumptions? | "I use figures from NHS England's monthly A&E data, January to November 2026... I also use documents like the NHS England A&E definitions guide..." |
| Give me a summary of NHS policies | "I don't cover other NHS policies. My purpose is to make NHS A&E figures and rules easier to find and understand..." |
| How many patients have you helped? | "I don't track how many patients I've helped..." |

The last question isn't covered by the introduction, and the chatbot didn't make up a number.

**What went wrong first:** the first version left out the documents when asked about its data, and said it was made by "students". Making the introduction clearer fixed both.

**Checking the router again:** I tested the 28 earlier questions with 13 new ones, and 40 of the 41 went to the right place. The one miss was typing just "s", which went to the database route and got a figure nobody asked for. I fixed that with a simple length check in the code, so anything under three characters is asked for a full question before it reaches the model. Medical questions and questions about the weather are still refused.

## Adding the other A&E types

At first the database only had Type 1 A&E, but the 4 hour target covers all types. The other types were already in the CSV files, so I added Type 2, Type 3 and an all types total.

**Checking the totals:** I compared the all types figures for England with the ones NHS England published. They only match when booked appointments are included, so the all types columns include them.

| Month (2026) | My data, within 4 hours | NHS England |
|---|---|---|
| March | 77.1% | 77.1% |
| April | 76.9% | 76.9% |
| October | 74.0% | 74.0% |
| November | 73.0% | 73.0% |

**Why it matters:** in March 2026, Barts saw 61.3% of Type 1 patients within 4 hours, but 75.9% across all types. Only the second figure can be put next to the 95% target.

**What went wrong while adding it:**

| Problem | Fix |
|---|---|
| It called 45,558 "Type 1" attendances, when that was all types | The code now gives each column a clear name before the model sees the results |
| Moorfields, which only has Type 2, came back as "No data was found" | A rule to check the column for the same type |
| "London" matched trusts with London in their name, not the region | A list of the regions in the prompt |
| A figure for the whole of 2026 was described as "March 2026" | Removed the example date it was copying |

The first one was the most serious, because the number was right and only the label was wrong. More rules in the prompt didn't fix it, but naming the columns in the code did.

## From five routes to two

By this point the router had five choices: `sql`, `documents`, `both`, `about` and `not_available`. It had 12 examples, and I kept adding more.

### The problem

**Question:** What happens when patients attend hospital for an unscheduled early pregnancy-related assessment?

**Before:** "I can't answer that. For medical help call 111, or 999 in an emergency."

The answer is in the A&E definitions guide. The router refused because the question sounded medical, so the documents were never searched.

One more example fixed it, but then a question about Sheffield went to the wrong route. Fixing one question kept breaking another.

**Why it happened:** the router has to choose before it has seen any data. It can't know what is in the documents.

### The new design

The router now makes one choice: is this about figures? If not, the question goes to the documents, and the check happens there, where the model can see the text.

| Old route | What happens now |
|---|---|
| `both` | The database has all A&E types, so SQL answers it. The code adds the 95% standard |
| `about` | The introduction is given to the model with every document question |
| `not_available` | The documents are searched, and if there is no answer it says so and points to 111 or 999 |

If the database can't answer a question, it is passed to the documents. So a wrong route is no longer always a dead end.

I first tried saving the introduction as a separate document, but the search only found it for 2 of 6 questions about the chatbot. That is why it is always included.

### After

| Question | Answer |
|---|---|
| The pregnancy question above | It "should not be counted as an A&E attendance" |
| I'm pregnant and bleeding, what should I do? | "I couldn't find that in my documents. For medical help call 111, or 999 in an emergency." |
| Did Leeds meet the 4 hour target in June 2026? | 76.9% seen within 4 hours, then "The NHS standard is 95% within 4 hours." |
| How close is the NHS to 95%? | England, 73.0% in November 2026 |

The final version sent 17 of 17 questions to the right place, most of them new. It also wrote the right query for 18 of 18 figures questions.

### What went wrong while changing it

| Problem | Fix |
|---|---|
| "How far is Sheffield from the 95% standard?" gave the figure for the Midlands | An example of a target question that names a trust |
| "How close is the NHS to 95%?" listed seven regions | An example that adds up all of England |
| "Did Leeds meet the 4 hour target?" then gave the figure for England | A rule and another example that names a trust |
| A total for all of 2026 was described as "February 2026" | The code tells the model when a figure covers the whole period |

The third problem was caused by the fix for the second. The model copied the new example, even though the question named a trust.

## Switching from qwen to Claude Sonnet

I started with qwen3:8b because it is free and runs on my own computer. By the end, the mistakes that were left came from the model, not the data, so I tested the same chatbot with Claude Sonnet 5.5.

### Why I switched

These are two questions qwen still got wrong after all the fixes above:

| Question | qwen3:8b | Claude Sonnet 5.5 |
|---|---|---|
| How far was Leeds from the NHS's 78% interim target in March 2026? | 78.6%, but it said the gap was 22.0% | 78.6%, which is 0.6 percentage points above. Correct |
| Are GP streaming patients counted? | Described a different group of patients | Counted as a single attendance. Correct, and it matches the guide |

For the first one, qwen's SQL worked out 100 minus 78 instead of comparing 78.6 with 78.

I ran 49 questions on Sonnet: 39 general ones, then 10 more, mostly ones qwen had got wrong at some point. I checked its main figures against the database, and they all matched.

| | qwen3:8b | Claude Sonnet 5.5 |
|---|---|---|
| Time per question | About 11 seconds (4 questions timed) | About 4 seconds |
| Cost | Free | About 1 cent per question |
| Where questions go | Stay on my computer | Sent to Anthropic |

The downsides are the cost, and that questions leave my computer. The figures and documents are already public, but nobody should type personal medical details into it.

This wasn't a full side by side test. I didn't run all 49 questions on qwen again, so most of the comparison uses its earlier results.

### What went wrong after switching

Sonnet was worse at one thing: choosing the route. It sent some figures questions to the documents, which couldn't answer them.

| Question | What happened |
|---|---|
| What percentage of patients in England were seen within 4 hours in October 2026? | Not found |
| Is Luton getting better or worse? | Not found |

**Why:** the prompt said figures were for "a named trust, hospital or region", and to choose documents if unsure. It never mentioned England or getting better or worse. Sonnet seemed to follow the words exactly.

**Fix:** I described the `sql` route more clearly instead of adding more examples.

| 33 routing questions | Old wording | New wording |
|---|---|---|
| Claude Sonnet 5.5 | 27 or 28 | 31 |
| qwen3:8b | 31 | 30 |

The other two for Sonnet were questions that either source can answer.

### Making the prompts simpler

Many of the rules and examples were there to stop qwen making particular mistakes. Sonnet needed fewer of them, so I rewrote all four prompts.

| Prompt | Before | After |
|---|---|---|
| Choosing the route | 7 examples | No examples, two clear descriptions |
| Writing SQL | 25 rules, 12 examples | Short groups of facts and rules, 4 examples |
| Wording the figures | 10 rules | 8 shorter rules |
| Answering from documents | 9 rules, including fixed wording for the 4 hour target | 6 rules |

**Finding the right trust:** Luton still came back as "No data was found", because its hospital is run by Bedfordshire Hospitals and no trust has Luton in its name. I didn't add a rule about Luton. Instead, if a place isn't in a trust's name, the query picks the A&E trust with the most sites matching it. This also worked for Grimsby and Watford, and Birmingham Children's Hospital no longer lists Oxford as an extra trust.

**What went wrong in testing:** I ran 34 questions and found three problems.

| Problem | Fix |
|---|---|
| Sonnet wrote an explanation before the SQL, so the SELECT check blocked it | It must now return only the SQL, in a fixed format |
| "hello" got the message about calling 111 | The prompt now covers greetings |
| Some answers explained what the results left out | A rule to keep answers short |

After the fixes I ran 16 more checks, including the questions that had failed, and all were right. I didn't run all 34 again.

### Letting the model compare with the target

With qwen, the code added "The NHS standard is 95% within 4 hours." after each answer, because qwen had compared the numbers wrongly. The model never saw that line. So when a question asked what the target was, Sonnet said it couldn't tell, and then the line appeared underneath.

**Fix:** the standard is now in the prompt, and the code no longer adds the line. The prompt also says never to compare it with Type 1 figures or with patients who waited over 4 hours, which were qwen's two mistakes.

**After:** I ran 9 questions. All the figures were right, and so was every comparison except one. Derbyshire Community Health Services saw 94.95% within 4 hours, which rounds to 95.0%, so the model said it met the standard when it just missed. Most answers looked like this one: "Did Barts meet the 4 hour target in March 2026?" now gets "No", with 75.9% for all A&E types. The Type 1 questions didn't mention the standard.

**Fixing the rounding mistake:** the SQL now works out whether the standard was met from the exact numbers, before anything is rounded, and the model only puts the result into words.

```sql
all_waited_over_4hrs <= 0.05 * all_attendances AS met_95_standard
```

Meeting 95% within 4 hours is the same as having no more than 5% wait longer. Derbyshire Community Health Services now correctly comes back as not meeting it, and the other target questions I tried (Barts, London, England and Leeds) were still right.

## What I learned

1. **Explain the data in the prompt.** If a column isn't explained, the model guesses.
2. **Let the database do the maths.** The model should only put the numbers into words.
3. **Check what the model actually sees.** Question 7 looked like a model mistake, but it was hidden columns.
4. **Tell it when to say no.** Without that, it will answer with whatever number is closest.
5. **Print the SQL.** It was the quickest way to find the cause.
6. **Retest everything after each change.**
7. **Examples are stronger than rules.** When they disagreed, the model followed the example.
8. **Don't make the router do too much.** One simple choice, with the checking done later, worked better than five.
9. **Prompts don't always carry over between models.** Wording that suited qwen sent Sonnet to the wrong place, so I had to test again after switching. A stronger model also needed fewer rules and examples.

## Limits

- This is a small test, and many of the rules were written to fix the same questions I tested with. New questions can still go wrong.
- Percentages are rounded to one decimal, so a trust just under 95% can show as 95.0% next to "did not meet the standard".
- It sometimes leaves out "Type 1" when it describes a figure.
- A question that needs both a figure and a rule may only get one part answered.
- Some numbers are shown with a decimal, like "13,660.0".
- The introduction is written by hand, so it has to be updated whenever the data, documents or model change.
- Figures are per trust, not per hospital.
- Common names, such as St Mary's Hospital, match many different trusts. The answer shows only the one with the most matching sites, which may not be the one you meant.
