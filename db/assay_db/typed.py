"""An extracted value's typed form, read from its stored text (owner, 2026-12-21).

**The stored text is the contract** (owner, 2026-11-30): a value is stored as text in its
kind's form (`assay_schemas.extraction.STORED_FORM`, `workers/assay_workers/worker/normal.py`).
The two expressions here are what PostgreSQL makes the generated columns
`extracted_fields.value_number` and `extracted_fields.value_date` from (migration 0031,
which froze its own copy; a test holds the two alike).

**A value that cannot be read gives NULL and never refuses a row**: a value kept as the page
writes it, a date that is no day of the calendar, a masked value, a value that is not a
string, a row with no kind. Each expression tests the text before it converts it, inside a
CASE, which PostgreSQL evaluates in order: a conversion never sees text it could refuse.
"""

from __future__ import annotations

KINDS = ("text", "date", "amount", "integer", "code", "percent")
KIND_CHECK = "kind IS NULL OR kind IN (" + ", ".join(f"'{k}'" for k in KINDS) + ")"

# The stored text of a row, whatever its JSON type; a string's own text for a string.
TEXT_OF = "(value #>> '{}')"
READABLE = "kind IN ({kinds}) AND masked IS NOT TRUE AND jsonb_typeof(value) = 'string'"
# `integer`: digits and a leading minus. `amount`, `percent`: also a point and decimals.
VALUE_NUMBER = f"""
CASE
    WHEN {READABLE.format(kinds="'amount', 'percent'")}
         AND {TEXT_OF} ~ '^-?[0-9]+([.][0-9]+)?$' THEN {TEXT_OF}::numeric
    WHEN {READABLE.format(kinds="'integer'")}
         AND {TEXT_OF} ~ '^-?[0-9]+$' THEN {TEXT_OF}::numeric
END
"""
# A date in the stored form, and a day of the calendar: the month's own length, with leap
# years. The outer CASE lets only four digits, a month and a day through; the inner one
# converts them, and `make_date` is given nothing it could refuse.
YEAR = f"substr({TEXT_OF}, 1, 4)::integer"
MONTH = f"substr({TEXT_OF}, 6, 2)::integer"
DAY = f"substr({TEXT_OF}, 9, 2)::integer"
LEAP = f"(({YEAR} % 4 = 0 AND {YEAR} % 100 <> 0) OR {YEAR} % 400 = 0)"
VALUE_DATE = f"""
CASE
    WHEN {READABLE.format(kinds="'date'")}
         AND {TEXT_OF} ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
         AND substr({TEXT_OF}, 1, 4) <> '0000'
    THEN CASE
        WHEN {DAY} <= CASE
                 WHEN {MONTH} IN (4, 6, 9, 11) THEN 30
                 WHEN {MONTH} = 2 THEN CASE WHEN {LEAP} THEN 29 ELSE 28 END
                 ELSE 31
             END
        THEN make_date({YEAR}, {MONTH}, {DAY})
    END
END
"""
