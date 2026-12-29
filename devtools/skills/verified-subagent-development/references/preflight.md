# The Pre-flight Scan

Part of verified-subagent-development. Run it once, before
dispatching Task 1.

Before dispatching Task 1, scan the plan once for conflicts, writing down
what you checked as you check it:

- tasks that contradict each other or the plan's Global Constraints
- anything the plan explicitly mandates that the review rubric treats as a
  defect (a test that asserts nothing, verbatim duplication of a logic block)

The scan's output is a table, not a verdict. One row for every pair of tasks
that share a file or an interface: the two tasks, what one produces against
what the other consumes, and what you found. One row for every task: whether
its own text agrees with itself — the tests it specifies against the code it
specifies, the files it creates against the files it later touches. "The scan
is clean" without those rows is not a scan you ran.

Write the table to the ledger. Rule on everything you find before execution
begins — each finding against the plan text that mandates it — and record
each ruling in the ledger. If the scan is clean, proceed without comment.
Rule on each conflict it surfaces — the spec is the binding authority, the
plan is its argument — record the ruling beside its row, and dispatch
Task 1. The review loop remains the net for conflicts that only emerge from
implementation.

## The trust boundary

Before dispatching Task 1, write `<workspace>/threat-model.md`. The adversary
package cannot be built without it. It is two lists, each line naming a
concrete input of this plan's code:

```
## Untrusted: an attack may use these
- <files the tools read: which ones, in what format>
- <command-line arguments and environment variables>
- <data from outside the process: a provider's JSON reply, a database row>

## Trusted: a failure that needs one of these is not a finding
- <objects the caller's own in-process code builds and passes in: adapters,
  handlers, config objects, subclasses of built-in types>
- <files only the repository's own maintainers write: which ones>
- <anyone who can already do the thing the code guards>
```

Take each line from the spec where it speaks. Where it is silent, decide,
and ledger each decision as a `Ruling:`. Hand the file's path to every
implementer and every fix round. It grows only by ledgered rulings.
