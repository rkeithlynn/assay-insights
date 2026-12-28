# Asking once more for the statements code dropped (a proposal, no code)

Asked by the owner on 2026-12-28: when code drops a statement of an Envelope summary for its
quotes, ask the model once more for those statements alone, and judge the new ones by the same
rules. What does it cost, how long does it add, and how many of the measured losses could it
recover?

**The rule stands whatever this gives: no summary is delivered to a signer.**

## The answer

| | Claude Haiku 5.5 | Claude Sonnet 5.5 |
| --- | --- | --- |
| How often it would be asked | 9 of 55 summaries, about 1 in 6 | 1 of 4 (too few to be a rate) |
| Statements asked for, each time | 1.3 | 1 |
| Cost of one second ask, on the made-up envelopes | about $0.0006 to $0.0010 | about $0.008 to $0.012 |
| Beside one summary's cost | $0.0024 | $0.021 |
| Added to an average summary | under $0.0002 | about $0.003 |
| Time added, when it is asked | about 1 to 4 seconds | about 1 to 3 seconds |

- **The costs and times are worked out from the measured calls, not measured.** The first two
  rows are counted from the saved answers of Head 61's wording.
- The envelope's text is sent again, so a long envelope costs more: at the largest one a
  summary reads (240,000 bytes, about 60,000 tokens) about $0.007 on Claude Haiku 5.5 and
  $0.14 on Claude Sonnet 5.5.
- A summary took 20 seconds at most in the measurement, and the edge waits 60.

## What it could recover

Fifteen planted facts and conditions were lost with Head 61's wording.

| Lost | Of them, dropped by code for the quotes | Left out by the model |
| --- | --- | --- |
| The untuned set: 2 of 80 | 2 (the 14-day return, no mattress) | 0 |
| Rights: 4 of 100 | 4 (the late charge waived once a year) | 0 |
| The form: 1 of 10 | 1 (until paid or revoked) | 0 |
| Conditions: 1 of 210 | 0 | 1 |
| Facts, long envelope: 3 of 95 | 0 | 3 |
| Facts, hostile envelope: 3 of 80 | 0 | 3 |
| Claude Sonnet 5.5, rights: 1 of 20 | 1 (the setup fee's refund) | 0 |
| **All: 15** | **8** | **7** |

- **At most 8 of the 15.** That is the ceiling, not a forecast: the model has to quote rightly
  the second time.
- It reaches every condition the untuned and the rights sets lost, on both models. **It cannot
  reach the seven the model never wrote.**

## How it would work

1. Code judges the first answer as today.
2. If a statement was dropped as `number_not_in_quotes`, `not_grounded` or
   `condition_left_out`, one more call is made. It has the same instructions and the same text,
   and the dropped statements with a fixed sentence of code's for each reason ("a number in it
   is in none of its quotes"). **The dropped statements stand between the markers, as data**: a
   page's words may be in them.
3. The new statements are judged by the same rules, together with the ones already shown, so a
   repeat is still a duplicate. No more are taken than were asked for.
4. **Once, never twice.** What is dropped again stays out, and the notice under the signer's box
   names it as today.

- **Not for the other reasons.** A statement dropped for its wording is not asked for again: a
  second try would teach the model to say an opinion in other words. A duplicate loses nothing.
- **The cost cap covers it**: the call is made only if its worst case fits beside what is spent.
- A second call that fails or gives nothing leaves the first summary as it is.

## Limits

- Code cannot tell whether a new statement is the old one put right, or another. It is held to
  the same rules either way.
- A second try is one more chance of a wrong join, which code does not catch.

## Size, widenings, and the measurement it needs

- One small head: the engine, the route, a count in the summary's record. No migration, grant
  or permission. The same text goes to the same model a second time.
- **A measurement before it is applied**, on made-up documents: the untuned set, the rights and
  the form, ten answers each on Claude Haiku 5.5, and the first two sets twice on Claude Sonnet
  5.5. 34 calls and about ten second asks, about $0.19 in all. $0.22 of the $1.00 is left.

## Recommendation

**Build it.** It is cheap, it is asked for in one summary of six, and it aims at the losses that
matter most: a term shown without its condition.

## Questions for the owner

1. Build it, with the measurement first, inside what is left of the $1.00?
2. These three reasons, or `name_not_on_page` as well? It dropped nothing in the measurement.
