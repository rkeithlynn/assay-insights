# An ID's number cut to its last four in a package's text (a proposal, no code)

Asked by the owner on 2026-12-28: can an ID's number be cut to its last four in the
package's text before it is stored, so that the whole number is never kept and never goes
to the analysis model? Which checks need the whole number, can they run in the worker first,
and what would be lost?

## The answer

**Yes for the stored text and the analysis model, with one limit: code can cut only a number
it finds.** Every check that needs the whole number is plain code and can run in the worker,
at the read, before the text is stored. Nothing the analysis does today is lost.

**It does not keep the whole number from three other places:**

| Where | Why | Until when |
| --- | --- | --- |
| Textract | It reads the photograph | Not stored there |
| The ingest model | It reads the page to find the number (a way to narrow this is below) | Not stored there |
| The uploaded photograph, in the cases bucket | It is the document | The file period; with 0, about five minutes after the read (Head 59) |

## Which checks need the whole number

| Check | Needs it | Where it runs today | In the worker first? |
| --- | --- | --- | --- |
| The check digits of a machine-readable zone: the document number's, the optional number's and the whole zone's | **Yes**, every character | The API, from the stored text, at each analysis | **Yes.** It is plain code. The worker stores the result: how many were checked, which failed (fixed words), whether OCR read the page, and the zone already cut for showing |
| That the number the ingest model gave is on the page | **Yes** | The worker | It runs there already. The value it stores is already the last four |
| The zone's check digits for the birth date and the expiry date | No | The API | It goes with the first row |
| Birth dates agree; expiry date | No | The API, from stored values | Not needed |
| Names agree; the barcode's name and dates; a file is the kind chosen | No | The API; the worker | Not needed |
| A model's quote is on its page | No | The API | It works on cut text, if the model was sent the same cut text |

No check compares an ID's number between two documents today.

## How it would work

After the values are extracted and before the text object is written, the worker:

1. runs the zone's check digits on the ID's pages and stores their result;
2. collects the ID's number from three sources: the value the ingest model gave and code
   found on the page, the number fields of the zone, and any run on the ID's own pages that
   has a sensitive number's shape (the rule that already masks what is shown);
3. replaces each with four bullets and its last four characters: on the ID's pages, and
   wherever the same number stands in the package's other files, such as an application that
   repeats it;
4. cuts the same words in the list of word positions stored beside the text, which holds
   every word a second time;
5. looks again: if a run of a sensitive shape is still on an ID's page, or no number was
   found on an ID at all, a count in the read's own record says so.

The API then uses the stored result of the zone's check, and never the zone.

## What would be lost

- **A second look.** Once the photograph is gone, the whole number is nowhere. A finding
  cannot be checked against it, and a later version of a check cannot be run on a package
  already read.
- **The model comparing whole numbers.** It would see last fours only, so two numbers that
  end alike would look the same to it. If the comparison is wanted, code can make it in the
  worker, on the whole numbers, and store "agree" or "differ".
- **The fraud design's match key for an ID number.** Its keyed digest would have to be made
  at the read. That is possible, and nothing of it is built.

## What could still remain, plainly

- A number OCR broke over two lines or spaced out, with an unusual shape, that the ingest
  model did not give.
- A second printing of the number that OCR misread by a character: it is no longer the same
  number to code, and is cut only if its shape is one of the known ones.
- An ID uploaded under another kind ("Other"). No rule would treat its pages as an ID's.

So the honest sentence for the legal review would be "cut wherever code finds it", not
"never kept".

## The ingest model

The same shape rule and the zone could be cut **before** the page goes to the ingest model.
It would then see most ID numbers as last fours. A number of an unusual shape would still
reach it, and step 2 would lose its best source for exactly those numbers. It changes what
the model reads, so it has to be measured. **My recommendation: build the first part alone,
and measure this one before deciding.**

## Also to know

An application prints a Social Security number, and a pay stub can print an account number.
Those are whole in the stored text and go to the analysis model in the same way. The same
step could cut them, by the values already marked sensitive. You asked about the ID only.

## Size and widenings

- One head: the worker's read, the API's use of the stored result, their tests. Packages
  already read keep their text until they end, a day to 30 days.
- **Widenings: none.** No migration, permission or new resource. It narrows what goes to the
  analysis model.
- **One measurement, on specimens only:** an analysis on whole and on cut text, about 40
  calls on Claude Haiku 5.5, about 10 cents. It would show whether the model takes the
  bullets for a fault in the document.

## Questions for the owner

1. Build the first part?
2. Social Security and account numbers in the same step, or the ID's alone?
3. Should the worker compare the number on the front with the zone's, and with one an
   application gives? It is the only moment it can.
4. Measure cutting before the ingest model?
