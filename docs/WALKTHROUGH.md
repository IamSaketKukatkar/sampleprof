# Walkthrough

How sampleprof works, file by file, in the order data flows through it,
followed by likely interview questions with honest answers.

## The big picture

```
your program's threads                       sampler thread (sampler.py)
  main:  <module> -> load -> parse             sleep ~10 ms (randomised)
  t2:    run -> worker -> wait        <----    sys._current_frames()
                                               walk f_back, build stack tuple
                                               weight = time since last sample
                                                         |
                                              stop()     v
                               Profile (model.py): frames, stacks, time slices
                                                         |
              +------------------+-----------------------+------------------+
              v                  v                       v                  v
     analyze.py: totals   analyze.py: folded      html.py: flame      diff.py: two
     per function, tree   stacks text             graph page          profiles + stats.py
              |                                                             |
        report.py: tables  <------------------------------------------------+
                         cli.py ties it all to commands
```

One idea runs through the whole design: **the sampler does as little as
possible while the program is running, and everything else happens after.**
While sampling it stores only tuples of integers. Names, files, merging,
statistics and HTML are all done once, at the end.

## 1. `model.py`: what a profile is

* `Frame(name, file, line)`: one function. `label` is the text shown to
  people (`parse (json/decoder.py:333)`). `identity` is `(name, file)`
  **without** the line number. The diff matches functions by identity, because
  adding a line above a function moves it but does not make it a different
  function.
* `Stack(thread, frames, samples, seconds)`: one distinct call stack, stored
  root-first as indexes into the frame table. `samples` is how many times it
  was seen; `seconds` is how much time those sightings stand for (see the
  sampler for why these are not proportional).
* `Profile`: `meta` + `frames` + `stacks` + `blocks`. `blocks` is the run cut
  into up to 20 consecutive time slices, each saying how many seconds each
  stack got in that slice. Only `diff` uses it.
* `from_dict` is the trust boundary. A profile file can come from anywhere, so
  every field is checked: types (`bool` is rejected where an `int` is
  expected, because `True` would otherwise pass as frame number 1), ranges
  (frame indexes must exist, seconds must be finite and not negative), sizes
  (stack depth capped at 4096, names at 4096 characters). Every failure is a
  `ProfileError` with the file name in it; the CLI prints that as one line.
* `clean_text` makes names printable: control characters become spaces (a file
  name with a line break in it would otherwise break the one-line-per-stack
  folded format) and lone surrogates (how Python represents undecodable bytes
  in a file path) are escaped so the text can be written as UTF-8.

## 2. `sampler.py`: taking the samples

`Sampler.start()` launches one daemon thread running `_loop`. The loop:

1. **Sleep until the next deadline.** Deadlines are `interval * uniform(0.7,
   1.3)` apart, so the sampler cannot fall into step with a program that
   itself does something every 10 ms. If it is already past the deadline it
   still calls `sleep(0)` once: that releases the interpreter lock so the
   program runs between two samples.
2. **Photograph.** `sys._current_frames()` returns the innermost frame of
   every thread. For each thread except itself, it walks `frame.f_back` to the
   root and builds a tuple of `id(code_object)` values. The code objects are
   kept in a dict, both to translate ids to names later and so an id cannot be
   reused by a different function while we still hold it.
3. **Weigh.** `gap = now - time_of_previous_sample`. That gap is the weight of
   every stack in this sample. When the sampler is on time, every gap is about
   one interval and this is the same as counting. When something held the
   interpreter lock for 300 ms, the sampler could not run; the one late sample
   then carries 300 ms instead of counting as "1".
4. **Record.** The stack tuple is turned into a small integer id (dict
   lookup), and the id is appended to an `array`. That is all: no strings, no
   file names, no objects created per sample beyond the tuple.

`stop()` joins the thread and calls `_build_profile`, which adds up samples
and seconds per stack, assigns each sample to a time slice, translates code
ids into `Frame` rows, and removes the profiler's own frames with
`_strip_internal` (under `sampleprof run`, everything from our launcher
through `runpy` to the user's first frame).

Other details:

* `MAX_WALK_DEPTH = 1024`: deeper stacks keep their innermost 1024 frames and
  get a marker frame at the root. A runaway recursion cannot make one sample
  cost unbounded time.
* `gil_interval`: optional. Sets `sys.setswitchinterval` while profiling and
  restores it afterwards. See "Why the rate tops out" in the README.
* Errors in the sampler thread are stored and re-raised by `stop()` as a
  `ProfileError`; a daemon thread dying silently would look like "no samples".
* `profile` (lower-case) is the context manager: `with sampleprof.profile()
  as s: ...; s.result`.

## 3. `idle.py`: the "is this thread waiting?" guess

Used only in `--mode cpu`. A pure-Python profiler cannot ask the OS whether a
thread is on a CPU, so it guesses from the innermost Python frame:

* `KNOWN_IDLE_FUNCTIONS`: a list of `(file name, function name)` pairs of
  standard-library functions that exist only to wait, like `Condition.wait`
  in `threading.py` or `select` in `selectors.py`.
* `called_name`: blocking C functions (`time.sleep`, `lock.acquire`,
  `sock.recv`) have no Python frame, so the innermost frame is the *caller*.
  The frame's `f_lasti` says which bytecode instruction it is paused on. If
  that is a `CALL`, the function looks backwards for the instruction that
  loaded the callable by name, and only accepts it if the instructions in
  between push exactly as many simple values as the call has arguments. So
  `time.sleep(1)` is recognised, `time.sleep(self.delay)` is "do not know",
  and `log(time.sleep)` is correctly *not* a call to sleep. The answer is
  cached per code object.

It is a heuristic by name. It is wrong when a user function is called
`sleep`, when blocking calls go through an alias, and for any blocking C call
not on the list. When unsure it says "not idle".

## 4. `analyze.py`: views of one profile

* `function_stats`: for each function, **self** weight (it was the innermost
  frame) and **total** weight (it was anywhere on the stack). A recursive
  function appears several times on one stack but is counted once, so total
  can never pass 100 %.
* `build_tree`: merges stacks that share a prefix into a tree; this is the
  data of a flame graph. It is a loop, not recursion, so stack depth is not a
  problem. The same function builds the two-sided tree for diffs (`into=`,
  `as_other=`).
* `to_folded` / `parse_folded`: the `root;child;leaf count` text format of
  Brendan Gregg's `flamegraph.pl`. Writing replaces `;` inside names. Reading
  accepts CRLF, comments, blank lines and repeated stacks, and reports the
  line number of a bad line. Folded files from other tools (py-spy, perf)
  can be loaded and used with `top`, `flame` and `diff`.
* `load_profile`: reads a file (size-capped) and picks the parser by the
  first character.

## 5. `stats.py`: the statistics, with no dependencies

* `betainc`: the regularised incomplete beta function, by continued fraction.
  Student's t distribution's tail area is one call to it (`t_two_sided_p`).
* `welch_t_test`: compares the means of two groups without assuming equal
  variance. Returns t, degrees of freedom and the p-value.
* `benjamini_hochberg`: turns many p-values into q-values so that, among the
  things flagged, the expected share of false alarms stays below alpha.
* `mean_confidence_interval`, `spearman`, `bootstrap_ratio_interval`: used by
  the benchmark scripts.

The tests check the p-values against a printed t table and against numerical
integration of the t density, which is an independent method.

## 6. `diff.py`: what got slower

* `_stack_keys`: for each stack, which functions it counts towards (the leaf
  for `--metric self`, every distinct function for `--metric total`).
* `_block_shares`: for one profile, each function's share of time *within
  each time slice*: up to 20 numbers per function.
* `diff_profiles`: computes before and after shares; for every function with
  at least 0.5 % share on either side, runs Welch's t-test on the two lists of
  slice shares; adjusts all p-values together; marks a row significant when
  q < alpha (default 0.01).
* `DiffResult.regressions_above(points)`: rows that are significant **and**
  grew by more than the threshold. This is the CI gate.
* `diff_tree`: one tree with both profiles, each scaled to total 1.0, so a
  path that vanished is still present with zero on one side.

Why slices: adjacent samples are not independent (the program stays in the
same function for a while), so treating each sample as an independent coin
flip overstates confidence. Slice-to-slice spread measures the real
variability, including that stickiness.

## 7. `html.py`: the flame graph page

* `flatten_tree` turns the tree into parallel arrays (parent index, label
  index, inclusive value, self value), parents before children. Flat arrays
  mean neither Python's JSON encoder nor the browser recurses through a stack
  thousands of frames deep. Paths under `--min-percent` are left out.
* `json_for_html` writes the data so it cannot break out of its `<script
  type="application/json">` block: all non-ASCII as `\uXXXX`, and `<`, `>`,
  `&` escaped too.
* The page has one inline style and one inline script. `content_security_policy`
  hashes both with SHA-256 and the `<meta>` tag allows only those hashes, with
  `default-src 'none'`. The script writes text only through `textContent`.
* The script lays boxes out with an explicit stack (no recursion), draws
  callers above callees, zooms on click, searches by substring, and in diff
  mode colours by change in share and can switch widths between "after" and
  "before".

## 8. `report.py`, `runner.py`, `fileio.py`, `cli.py`

* `report.py`: the text and JSON tables for `top` and `diff`.
* `runner.py`: `run_target` checks the script exists (or the module can be
  found), sets `sys.argv` and `sys.path[0]` like Python would, starts the
  sampler, runs the code with `runpy` as `__main__`, and maps the ending to an
  exit code: `sys.exit(n)` gives n, an exception prints its traceback and
  gives 1, Ctrl-C gives 130. The profile is returned in every case.
* `fileio.py`: `read_text_capped` (checks for a folder first, because opening
  one raises different errors on Windows and POSIX; 256 MB cap; UTF-8 only)
  and `write_text` (temp file created with mode `x` next to the target, then
  `os.replace`; `-` means stdout).
* `cli.py`: argparse subcommands. `_split_run_args` separates our options from
  the profiled program's arguments by hand, because everything after the
  script name must go to the program even if it looks like one of our flags.
  Numeric flags have validators; a usage error is one line and exit code 2.

## 9. `benchmarks/`

Not part of the installed package. `workloads/` holds small programs whose
true time split is known; `stdlib_workloads.py` holds four real workloads on
the standard library's own source. `accuracy.py`, `vs_cprofile.py`,
`overhead.py` and `diff_validation.py` produce the files in `docs/results/`
that the README quotes. `gil_latency.py` measures how late a sleeping thread
wakes up against a busy main thread (the reason for the rate ceiling), and
`throughput.py` times the reading commands on a large synthetic profile.
`_child.py` runs one workload under one profiler in a fresh interpreter and
`_harness.py` holds the shared table and result-file helpers.

## Interview questions

**1. Why sample instead of tracing every call like cProfile?**

Tracing runs extra code on every function call and return. That cost is paid
by the program being measured, and it is not spread evenly: a function that
makes a million tiny calls is slowed far more than one that does one big
loop, so the tracer changes the very ranking it reports. A sampler's cost is
fixed per sample (here about 100 times a second) no matter how many calls the
program makes. The price is that a sampler gives estimates with noise, has no
call counts, and can miss anything short and rare. In my measurements on
standard-library workloads the numbers are in the README: the sampler added a
few percent, cProfile added far more on call-heavy code.

**2. Your sampler runs in the same process and needs the GIL. Does that bias
the results?**

Yes, and I measured it rather than assume it. The sampler thread can only run
when the program's thread gives up the interpreter lock, and Python threads
only do that at certain bytecode boundaries. Two consequences. First, a
sample is not taken "now", it is taken at the next such point, so time can be
blamed on the wrong function. My `safepoint.py` benchmark is the worst case,
adapted from the Mytkowicz et al. paper: a function that spends milliseconds
inside one bytecode instruction gets about 0 % and the trivial function
called right after it gets nearly everything. Second, while a C function
holds the lock the sampler cannot run at all; I handle that by weighting each
sample by the time since the last one, which fixes most of the undercount
(numbers in the README). An out-of-process profiler like py-spy does not have
the first problem, because it reads the process's memory without needing the
lock.

**3. How do you know a change in the diff is real and not noise?**

Each profile is stored as up to 20 time slices. For a function I get its
share of time in each slice of "before" and each slice of "after", and run
Welch's t-test on those two groups. Because many functions are tested at
once, I adjust with Benjamini-Hochberg. Then I checked the checker: diffing
many profiles of the same unchanged program against each other (every flag is
a false alarm) and diffing against a version with a known slowdown (did it
catch it). Both tables are in the README. The result was one-sided: 1 false
alarm in 3,740 tests, but it missed every regression in 3-second profiles
and caught a +7.3 point one only 72 % of the time with about 3,800 samples.
So it is a gate that will not fail by accident, not a detector of small
regressions. The other honest limits: the test only sees variation *within*
a run, not between machines or days, and a program with long distinct phases
has high slice-to-slice spread, which makes the test more cautious still.

**4. Why is the flame graph HTML safe to open if function names are
attacker-controlled?**

Three layers. The data is embedded as JSON in a non-executable script block
with `<`, `>` and `&` escaped, so a name cannot close the block. The script
only ever assigns `textContent`, so a name is never parsed as HTML. And the
page's Content-Security-Policy allows exactly one script and one style, by
hash, and nothing else, so even if the first two layers had a bug an injected
script would not run. There is a test that builds a profile whose function
name is a `</script><script>` payload and checks the output still has exactly
two script tags, and I checked in a real browser that a script element added
at runtime is blocked.

**5. What would you do differently for a production profiler?**

Move the sampler out of the process. Reading another process's memory (what
py-spy and Austin do, and what Python 3.15's own `profiling.sampling` does)
removes the GIL dependency, so samples are not tied to bytecode boundaries,
overhead on the target is close to zero, native C frames become visible, and
you can attach to a program that is already running. It needs native code and
per-version knowledge of interpreter internals, which is exactly what this
project chose not to have. Inside the current design, the next things I would
add are line-level attribution, multi-run input for the diff (variation
between runs, not only within one), and `asyncio` task awareness.
