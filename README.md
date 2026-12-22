# heal-yield

**A measurement harness for self-healing test loops.** Point it at a pinned open-source
Python package; it generates tests, runs them, repairs the failures, and publishes
**first-pass vs post-heal numbers for that run** — including the runs that went badly.

The generate → run → repair loop is commodity. This tool is not the loop. It is the
**ledger**: every candidate gets exactly one terminal disposition from a closed enum, the
dispositions sum to N, and every published number is recomputed from stored artifacts by
`heal-yield verify` — no API key, no Docker, no re-execution, no trust.

The generator is a **subprocess contract**, not a Python entry point, so the harness can
measure a tool it did not ship.

---

## Status: six runs of one configuration, no headline claim

Read this before reading anything else in this repository.

The harness is built and its test suite is green against an offline fixture generator. **Six
runs of one configuration have been made, five complete**: `cachetools`, model `gpt-oss-120b`
reached through a free multi-provider gateway. Heal yield across the five complete runs was
**9.5%–52.9%** (median 36.8%); first-pass green was **26.9%–37.0%**. The claim is the spread: a
single run's heal yield on this setup is not the tool's heal yield. One run failed on a gateway
error and was replaced; it is kept and disclosed. Cost was *unmetered* (the endpoint reports no
price), which is not zero. `packaging` and `textdistance` have not been run. The artifacts, with
the caveats in full, are in [`heal-yield-runs`](https://github.com/SahilSinghDiwan/heal-yield-runs)
at `b5e78d0`. **Four harness defects affected these numbers**; see
[Known defects in runs r1–r6](#known-defects-in-runs-r1r6) before quoting any of them.

Two limits are **declared-as-unset** for the same reason:

| Value | Meaning | Status |
|---|---|---|
| Per-run USD ceiling | tripping it truncates the run, loudly | **not yet measured** |
| Per-candidate time limit | exceeding it is disposition `timeout` | **not yet measured** |

Both are meant to be fixed from an *observed* run. The six runs above used a ceiling of $1
(inert, as cost was unmetered) and a 120 s limit, both **the operator's choice**, not
measured values, so the tool still has
**no default for either** — `heal-yield run` requires both on the command line and exits
rather than choosing for you. See [METRICS.md](METRICS.md), *Declared-as-unset values*.

Mutation score (metric 7) is **deferred to increment 2** and declared as deferred, not
omitted.

---

## The definitions come before the numbers

Every number this tool publishes is defined in **[METRICS.md](METRICS.md)**, which is
normative, and each definition is enforced by `heal-yield verify`. The one-line summary:

| # | Metric | Definition (short) |
|---|---|---|
| 1 | Generated candidates (N) | distinct **test functions** emitted before any filtering; a file that fails to collect still contributes every function in it, and N never shrinks |
| 2 | First-pass build rate | `builds₀ / N` — collect succeeds with the candidate added, **zero repair attempts allowed** |
| 3 | First-pass green rate | `passes₀ / N` — passed the terminal 5-of-5 flake gate **having required zero repair rounds** |
| 4 | Post-heal green rate | `passes_k / N` after at most **k = 3** repair rounds, published **per round** |
| 5 | **Heal yield** | `rescued / failed₀` — of everything that did not pass at round 0, what the loop rescued. **Suppressed entirely below a denominator of 10.** |
| 6 | Net coverage delta | line and branch **separately** plus a combined figure; never one blended "coverage" number |
| 7 | Mutation score | **deferred to increment 2**, declared |
| 8 | Cost | USD + tokens for the run, `$ / surviving test`, `$ / net-new covered line`, and **per-repair-round attribution** |
| 9 | Disposition ledger | one terminal disposition per candidate from a **closed enum**; the report asserts `dispositions sum to N` and `verify` re-checks it |
| 10 | Assertion-weakening guard | candidates rejected for deleting a test, weakening an assertion to a tautology, adding `skip`/`xfail`, or replacing attributes of the package under test — **reported even when zero** |

A candidate **passes** only by passing **5 of 5 consecutive executions** with no code change.
The gate is applied once, to the survivor pool, at the end, with one process per test file —
so a candidate can pass at round 0, enter the pool, and still fail the terminal gate. It is
then **not** a first-pass success.

## Results

The heal yields in this table are the **published** figures, under version 1 of the
definition. Under the current definition only r2 and r6 have enough first-pass failures to
report one; see defect 4 in [Known defects](#known-defects-in-runs-r1r6).

| Repo | N | First-pass green | Post-heal green | Heal yield | Cost | Run SHA |
|---|---|---|---|---|---|---|
| `cachetools` r1 | 26 | 26.9% | 38.5% | 15.8% (3 of 19) | unmetered | `heal-yield-runs@b5e78d0` |
| `cachetools` r2 | 25 | 28.0% | 60.0% | 44.4% (8 of 18) | unmetered | `heal-yield-runs@b5e78d0` |
| `cachetools` r3 | 30 | 30.0% | 36.7% | 9.5% (2 of 21) | unmetered | `heal-yield-runs@b5e78d0` |
| `cachetools` r4 | 29 | 34.5% | 58.6% | 36.8% (7 of 19) | unmetered | `heal-yield-runs@b5e78d0` |
| `cachetools` r6 | 27 | 37.0% | 70.4% | 52.9% (9 of 17) | unmetered | `heal-yield-runs@b5e78d0` |
| `cachetools` r5 | — | `generator-failed` (gateway 502), not eligible; replaced by r6 | | | unmetered | `heal-yield-runs@b5e78d0` |
| `packaging` | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | — |
| `textdistance` | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured | — |

The three targets were **declared before any run**, along with nine more, in
[`heal_yield/data/manifest.yaml`](heal_yield/data/manifest.yaml) — that declaration is the
anti-cherry-picking mechanism. Adding a repo is a versioned manifest bump with a stated
reason, not a command-line flag. Module lists are derived mechanically and never hand-picked:
**at most** 5 modules, by statement count, after excluding `__init__.py`, `__main__.py`,
compat and version shims, anything under a test directory, and any module under 20
statements. "At most" matters — for `cachetools` the rule yields **4** modules, not 5: the
package has five source files and the largest, `__init__.py`, is excluded by the rule. Every
run stores the whole selection in `modules.json`, including each rejected module and why.

Statement counts come from `heal_yield/modules.py`'s own AST walk, which approximates but is
not identical to coverage.py's; the tool also skips `conftest.py`, `setup.py` and `testing/`,
`.tox/`, `.venv/`, `build/`, `docs/` directories. The manifest's rule text says exactly this
as of v1.0.1 (v1.0.0 wrongly said the counts came from coverage.py; it was amended before any
run existed). `modules.json` records what was actually applied.

Target modules' existing tests are removed before a
run so every target starts from the same baseline; **this is not a claim to improve on the
maintainers' suites**.

Each row carries the `heal-yield-runs` commit SHA it was recomputed from, and any reader can
reproduce the recomputation offline. With the corrected outcome reader (defect 2 below),
`verify` reports one evidence disagreement in r3; the other five runs verify.

## Known defects in runs r1–r6

Four defects in the harness that produced r1–r6 changed the published numbers. All are fixed
in the code; the published runs are append-only and stay as written. Corrected repetitions
are pending, and no number in the table above should be quoted without this section.

1. **The repair round discarded passing tests.** Every undecided candidate, passing ones
   included, was sent back to the model for repair. When the model's rewritten file left a
   passing function out, the guard rejected it as "candidate was deleted by the repair". In
   the five complete runs, all 30 `weakened-rejected` candidates carry that reason; 18 of
   them had passed at round 0, and 23 were passing at their last execution. The model also
   rewrote passing functions it kept: no round-0 passer's function reached the flake gate
   unchanged. First-pass green is therefore understated in every complete run (round-0
   passes before the gate: r1 22 of 26, r2 13 of 25, r3 26 of 30, r4 21 of 29, r6 16 of 27,
   against published first-pass green numerators of 7, 7, 9, 10 and 10).
2. **Parametrized tests were always read as failed.** Outcomes were matched by a node-id
   suffix, which a parametrized id (`test_x[case]`) never matches. One published candidate
   is affected: r3 `test_cachetools_func.py::test_basic_caching_decorator`, which passed all
   five cases at round 0 and was recorded `failed`.
3. **A repair could replace the code under test.** The r3 round-3 repair of
   `test_cachetools__cached.py` runs `cached._wrapper = _patched_wrapper` at import time.
   Eight tests in that file are published as `passed` (seven first-pass, one healed) although
   they ran against the model's replacement. The flake gate ran every file in one process, so
   the patch also reached `test_cachetools_func.py`, whose six gate candidates failed all five
   executions and are published as `still-flaky`. Repairs in r1 (`cachetools.func`, round 1),
   r2 (`cachetools._cached`, round 2) and r4 (`cachetools._cached`, round 1) did the same, but
   a later round replaced those files before the gate. No first-round file in any run does it
   (0 of 24). Such files are now rejected, in every round, and the gate runs one process per
   file. [METRICS.md](METRICS.md), *Target patches*, says what the check cannot catch.
4. **Heal yield counted some first-pass passes as failures.** The denominator was everything
   that did not end as a round-0 `passed`, so a test that passed at round 0 and was then
   dropped, broken by a repair, or found to add no coverage counted as a first-pass failure,
   and one restored by a later round counted as healed. Restated from the stored round-0
   outcomes: r1 1 of 4, r2 5 of 12 (41.7%), r3 0 of 4, r4 5 of 8, r6 6 of 11 (54.5%). r1, r3
   and r4 fall below the minimum denominator of 10, so they have no heal yield. (r3 is 0 of 5
   from `run.json`, before correcting for defect 2.) This restates the arithmetic only: it
   does not undo defects 1 and 3, which changed what the loop did.

Since fixed in the same pass, with no effect on a published outcome found: a `pytest.skip()`
inside a test body was read as a pass (no published run contains a skipped report), and
repair feedback was truncated twice (5 of 63 published feedback files exceeded the model-side
limit, and 10 of 404 candidate sections were cut from the prompt).

## Install

```
git clone https://github.com/SahilSinghDiwan/heal-yield && cd heal-yield
python -m venv .venv && . .venv/bin/activate
pip install -e .
```

## Run it for free, right now

The fixture generator is deterministic, offline and costs nothing. This exercises the whole
harness — generation, repair rounds, the flake gate, the guard, the ledger, the report:

```
heal-yield run --repo cachetools --ceiling-usd 1 --per-candidate-timeout 60 --install
```

A fixture run is marked `fixture: true` and is **mechanically barred from being a headline
repetition**. It describes the harness, not a model.

Then recompute every number it printed, from the stored artifacts, with nothing re-executed:

```
heal-yield verify --run <the run directory it named>
```

## A paid run — one command

This is the only command that spends money. The six published runs used the same generator
against a free gateway (`--model gpt-oss-120b --unmetered`, base URL `localhost`); this paid
form, against `api.anthropic.com`, has not been run.

```
ANTHROPIC_API_KEY=... heal-yield run \
  --repo cachetools \
  --generator "python -m heal_yield.generators.anthropic_gen --model claude-sonnet-4-5" \
  --ceiling-usd <the most you are willing to lose> \
  --per-candidate-timeout <seconds> \
  --install \
  --yes-spend
```

Notes, in the order they will bite:

- `--yes-spend` is mandatory for any generator that is not the fixture. Without it the
  command exits 2 before cloning anything.
- `--ceiling-usd` and `--per-candidate-timeout` have **no defaults** and must be named. Both
  are declared-as-unset above; whatever you pass is recorded in `metadata.yaml` and rendered
  in the report as **your choice, not a heal-yield recommendation**.
- The ceiling is hard. Tripping it publishes the run in full with `status: truncated`, and a
  truncated run can never be one of the 5 repetitions behind a headline claim.
- A generator that exits non-zero — no API key, a rate limit, a model id the API no longer
  serves — ends the run with `status: generator-failed` and exit code 1. It is written in
  full and is equally barred from a headline claim. The reference generator does **not**
  retry: a transient API error ends the run, and whatever was spent before it stays spent
  and stays in the ledger.
- The model is chosen by the generator's own `--model`, inside `--generator`. The id
  published in `metadata.yaml` and `report.md` is the one the API reports having served,
  read from the generator's usage records — not a flag on `heal-yield run`.
- Run artifacts land under `$HEAL_YIELD_RUNS` (default `../heal-yield-runs/runs`). That
  repository's layout and its append-only policy are specified in
  [RUNS-REPO.md](RUNS-REPO.md). It is at
  [`heal-yield-runs`](https://github.com/SahilSinghDiwan/heal-yield-runs).
- Repeat with `--repo packaging` and `--repo textdistance` for the other two v1 targets.

## Measure your own tool

The generator seam is a command line, so any tool that can write files into a directory can
be measured. `heal-yield` invokes it once per module per round:

```
<your command> --module <dotted.path>
               --source-file <path to the module under test>
               --repo <path to the checkout>
               --out-dir <where to write test_*.py>
               --round <0..k>
               --meta-out <path to write a JSON usage record>
               [--feedback-file <captured build/test output from the previous round>]
```

It must write zero or more `test_*.py` files into `--out-dir`, write `--meta-out` as JSON
with at least `{"model", "prompt_tokens", "completion_tokens", "usd"}`, and exit 0. Prompts,
retries and model choice are yours. The harness measures; it does not prescribe.

## Verify a run someone else published

```
heal-yield verify --run runs/<dir>
```

Seven independent checks, reported separately because they fail for different reasons:
**integrity** (do the artifacts still hash to `SHA256SUMS`?), **ledger** (one enum
disposition each, summing to N), **evidence** (re-read each execution's raw pytest output —
every repair round's and each of the flake gate's five — and re-derive the outcome), **disposition-evidence** (is each disposition entailed by that
candidate's own rounds — `passed` requires a five-pass gate record), **arithmetic** (recompute
the metrics block), **coverage** (re-read the stored coverage XML), and
**headline-eligibility**.

A run is recomputed under the metric definitions it was published with. To restate an older
run under the current ones: `heal-yield report --run runs/<dir> --metrics-version 2`.

`verify` never imports the target package, never starts pytest and never contacts a model. If
it ever needed to, the tool's central claim would be false.

## Tests

```
python -m pytest -q
```

174 tests, entirely offline, against the fixture generator — including an end-to-end run
through the loop, the ledger invariant, the assertion-weakening guard, the published r3 file
that patched its own target, and the refusal to
invent either unset limit. The paid generator is exercised with its one network call
replaced; no test makes a request.

## Scope

Python and pytest only. One model at temperature 0.0; model comparison is increment 2. CLI
only — no GitHub Action. Not a test generator you should adopt: a **measurement harness that
ships with a reference loop**.

## License

MIT.
