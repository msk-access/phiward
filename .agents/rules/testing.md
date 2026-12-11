# Testing rules

How tests are added, changed and audited in phiward. AGENTS.md links here.

## Adding and changing tests

- Write one test per behaviour, not one per input. Use `pytest.mark.parametrize` for the
  inputs.
- Before you add a test, search the existing tests for the same behaviour. Extend or
  parametrize those first. Add no new test file if one already covers the module.
- Test public behaviour only. Do not test private helpers, and do not write a test whose only
  assertion is that a mock was called. Existing tests are not rewritten for this rule alone.
- When a test fails, fix or replace it. Do not add a second test beside it. AGENTS.md's rule
  still holds: say what the old test asserted, why that is now wrong, and what replaces it.
- In every PR summary, report the tests added, modified and deleted, with one line of
  justification for each new test.

## Test audit

- When to audit: on request, or when a module's test lines grow well past its source lines.
  About 1.5 times is the signal to look. It is a guide, not a limit: a guard with many refusal
  paths may need more.
- Never delete a test only because coverage stays the same. Confirm with mutation testing
  that the kill rate does not drop: `uvx mutmut run` (a tool, not a dependency), once before
  and once after the deletion. Remove the `mutants/` folder before each run, or a deleted test
  still counts. Run the module's own tests only, and check that the folders they read (for
  example `plugin/`) are in mutmut's copy of the tree.
