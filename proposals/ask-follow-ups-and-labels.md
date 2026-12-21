# Proposals: follow-up questions, and answers that name internal labels (2026-12-21)

**Proposals only. Nothing here is built, and no billed call was made for it.** Written
after the owner's test of 2026-12-21 (four questions in one conversation, a tenant with 136
ready documents). What was read, all read-only: the API's own "question answered" log
lines (numbers and codes) and the code.

## What the four questions looked like in the log

| Question | Hits counted of 100 | Passages | Documents in play | Values sent | Tokens in | Answered | Citations |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 35 | 12 | 10 | 118 | 5,464 | yes | 6 |
| 2 | 40 | 12 | 10 | 127 | 5,916 | yes | 10 |
| 3 | 79 | 12 | 12 | 136 | 5,623 | yes | 3 |
| 4, the follow-up | 22 | 12 | 10 | 304 | 11,069 | **no** | 0 |

- Each question was embedded by itself and searched by itself: 0.37 to 0.43 seconds, of
  which the embedding 0.16 to 0.21. No question needed the second, larger search.
- The earlier turns were in the fourth question's data, as text: the last three questions
  and their answers ("Earlier in this conversation"). **The documents those answers were
  drawn from were not**: the fourth question's ten documents were the ten its own words
  found.

## 3a. A follow-up question

### Why it failed

"Which of those loans ..." has no word that finds the loans. The search is made on the
question alone, so it returned ten documents that match "loans" and "term" in general.
With more than 50 ready documents only the search's documents are in play. The model was
then shown the earlier answer's sentences about some loans and the values of ten other
documents, and said it had no record of them.

### Three fixes, smallest first

| # | Fix | What it does | Time | Money |
| --- | --- | --- | --- | --- |
| 1 | **Carry the earlier turns' cited documents into the next turn** (proposed) | The documents the last three answers cited join the documents in play, with their values and signers, before the search's own. Code only | No call added. One more database read (milliseconds), and a longer prompt for the answer call | The added prompt: about 150 to 600 tokens a carried document (values and signers, no passages). Ten documents: about $0.005 to $0.02 a follow-up on Claude Sonnet 4.6, $0.0002 to $0.0007 on Claude Haiku 5.5 |
| 2 | Search on the previous question and this one together | The text that is embedded is the previous question, then this one. Code only | None: the same one embedding call | A few more embedding tokens: under a thousandth of a cent |
| 3 | Rewrite the question with a model call | A first call turns the follow-up into a question that stands alone ("Which of the loans of A, B and C has the longest term?"), from the last three questions and answers; that text is embedded and asked | **One more model call before the search: about 1.1 to 1.5 seconds** (a reply of about 60 tokens; measured on 2026-12-20, short answers took 1.1 s on Claude Haiku 5.5 and 1.2 s on Claude Sonnet 4.6) | About 1,500 tokens in and 60 out: **$0.0002 a question on Claude Haiku 5.5, $0.006 on Claude Sonnet 4.6**, on every question that has an earlier turn |

**Fix 1, as proposed.**

- **Which documents:** those cited by the answers of the turns the model is shown (the
  last three), the most recent turn first, at most 20. Each stored answer already holds
  its citations' document IDs, and those objects are already read for the earlier turns'
  text: no new read path.
- **Checked as any document in play is:** only a document that is ready now, read at its
  content attempt. A document processed again since is read as it is now; one that is no
  longer ready is left out.
- **What is carried:** its grounded values and its signers, as for any document in play.
  **Not its earlier passages**: a passage is text of a page as it was indexed then, and
  only the search's own hits are checked against the `chunks` rows. If the search finds a
  carried document, its passages come with it as today.
- **What the user sees:** the "Drew on" line counts the carried documents.
- **It stays inside the limits there are:** the 80 values a document, the byte ceiling of
  the request, the cost cap of a question.
- **Known limits.**
  - It answers "which of those" from the values. If the thing asked for (a loan's term) is
    not an extracted value of those documents and no passage of theirs was found, the
    model can say so about the right loans, and no more. A list question over values is
    what the structured path of 4b is for.
  - A follow-up that changes the subject carries documents it does not need: more prompt,
    no harm.
  - **An earlier answer that named a label ("D1") misleads the next turn**: labels are
    given afresh in every request, so the same label is another document then. That is a
    second reason for 3b.
- **Size:** part of one head, with the prompt changes of 4e (both are the Ask page's
  request; no migration, no grant).

**Fix 2: not proposed by itself.** It costs nothing, and it is blunt: two unrelated
questions in a row would each pull the other's documents into the search.

**Fix 3: only if fix 1 proves too little, and measured first.**

- It is the only one that helps a follow-up whose documents were never cited ("and the
  ones from October?").
- **What it adds beside time and money:** a second prompt whose input is earlier answers,
  which are made from document text; its output becomes the text that is searched and
  asked. The worst a hostile document could do through it is steer which of the tenant's
  own documents are searched. It needs its own fixed instructions, a strict tool, a usage
  row, a reservation under the question's cost cap, and a part on the timing line.
- **Which model:** the tenant's own selected query model, never another: a tenant's text
  goes only to the model the tenant selected.
- A billed measurement on made-up conversations before it is applied, told first.

## 3b. An answer that names internal labels ("D1, D6, D7")

### What is known

- The instructions already say: "refer to a document by what it is and who it concerns
  ..., never by its label." Claude Sonnet 4.6 did it all the same on 2026-12-21.
- **Not reproduced on made-up documents:** of the 88 answers of the measurement of
  2026-12-20 (eight clean promissory notes, each with a title and a borrower), none named
  a label, on either model.
- **Likely, not shown:** the model falls back on the label when a document gives it
  nothing to call it by (no title or party among its values), or when several documents
  are of one kind for one person.

### Three ways, smallest first

| # | Way | What it does | Cost |
| --- | --- | --- | --- |
| 1 | **Code replaces a label in the answer** (proposed) | After the reply is read, a word that is exactly the label of a document of this request is replaced by that document's file name, with its received date where two share a name: the words the links under the answer use. Counted in the log | None. No prompt change, no call |
| 2 | Give the model a name to use | Each document's heading in the data gains a line made by code from its own values: its title and its first party ("Refer to it as: Promissory Note, Ada Testperson"). Document content, inside the data markers like every value | A prompt change: to be measured first. About 20 tokens a document |
| 3 | Ask again when an answer names a label | The reply is treated as not usable and the question is asked once more | A second answer call on such questions: 2 to 4 seconds and the call's cost again. Not proposed |

**Way 1, as proposed.**

- **Only a label of this request's documents, as a whole word**, and never one that also
  stands in the data itself as other text (a unit "D2" in an address is left alone).
- **The answer is stored as replaced**, so that an earlier answer shown to the next turn
  holds no label.
- The file name is the tenant's own, shown to the tenant's own user, as on the links.
  Nothing new reaches the model.
- A test: every label of the request is gone from the answer shown and stored; a word
  that only looks like a label stays; a label of no document stays.
- **Known limit:** "the first document" or "document 3" in an answer's wording is not a
  label and is not caught.

**Way 2, measured before it is applied** (approved up to 25 cents; **not run: the owner is
told first**).

- **The made-up data must first reproduce the fault**: documents with no title and no
  party among their values, several of one kind for one made-up person, and a follow-up
  turn whose earlier answer is in the data.
- **The calls, as planned:** Claude Sonnet 4.6, the model that did it: 3 questions, the
  present data and the data with the name line, 2 answers each: 12 calls, about $0.15.
  Claude Haiku 5.5: the same, 10 answers each: 60 calls, about $0.04. **About $0.19.**
- **Counted:** answers that name a label, before and after; that every reply is still one
  valid call of the tool; that the citations and the values given do not move.
- If the made-up data does not reproduce the fault under the present wording, the
  measurement stops after the first Sonnet calls (about 5 cents) and says so.

## The order proposed

1. One Ask head, no migration: the prompt changes of 4e (approved), **3a's fix 1** and
   **3b's way 1**.
2. The measurement of 3b's way 2, when the owner says.
3. 3a's fix 3 only if follow-ups still fail after the owner's next test.
