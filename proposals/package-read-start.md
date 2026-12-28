# Starting a package's read within seconds (built as Head 57)

Asked by the owner on 2026-12-28, and approved to build the same day.

**One correction, made while building.** "Nothing starts twice" below was not quite true: a
job that arrived after the first try had its grant would have started a second try. The
starter now drops a job for a package whose read is under way.

## What sets the time today

1. GuardDuty's verdict on each file reaches the cases function. The last clean one makes the
   package `ready`, in the database, and nothing else happens.
2. The sweeper runs every five minutes (`SWEEP_SCHEDULE`). It finds a ready package with no
   record of a read and puts a job on the ingest queue. **This wait is the whole of the "up
   to five minutes"; two and a half on average.**
3. The starter takes the job at once and starts the packages state machine. A worker slot is
   claimed and a Fargate task starts. From the measurements on documents, a task takes 17 to
   50 seconds to start, 28 at the median.

Only step 2 can be brought to seconds. The first page is then read about half a minute after
the last verdict, or later when all of the tenant's worker slots are in use.

## Proposed: the cases function sends the job itself

When it records the verdict that makes a package `ready`, and that transaction has been
committed, the cases function puts the same job on the same queue.

- **The sweeper stays as it is, as the net.** If the send fails, the verdict stands, one
  WARNING line is logged, and the read starts at the next sweep as today.
- **Nothing starts twice.** An execution is named after the package and the number of the
  try, so a job sent by both is one execution.
- A repeated scan event sends nothing: only the verdict that changed the state does.
- A suspended tenant's package waits, as today: the starter holds its job.

## The widenings it needs

| # | What | Who |
| --- | --- | --- |
| 1 | `sqs:SendMessage` on the ingest queue | The cases function's role |
| 2 | The ingest queue's policy names that role among its senders | The queue |
| 3 | The VPC's SQS endpoint policy admits that role for that queue | The endpoint |
| 4 | The queue's address in the function's environment | - |

No database grant, storage session, key or new resource. **The cost of it, plainly:** the
function that handles outside scan events could then put a job on the ingest queue. A job is
two IDs. The starter and the claim check both against the database, so the worst a wrong job
can do is start a read of a package that is ready, or nothing.

## The other ways

| Way | Starts within | Why not |
| --- | --- | --- |
| The sweeper every minute | A minute | No widening, but five times the runs; not seconds |
| The cases function starts the state machine itself | Seconds | A stronger permission (`states:StartExecution`, and the `states` endpoint), and a second starter beside the one that checks for suspended tenants |
| The page asks for the read when it sees the package ready | Seconds, only while the page is open | The future API has no page |

## Size

One small head: the function, three policies, their tests, one isolation check. No migration.
Preview: the pipeline image and its functions, the worker's image and task, the function's
policy, the queue's policy and the SQS endpoint's policy.
