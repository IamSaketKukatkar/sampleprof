# sampleprof

**A sampling CPU profiler for Python that shows where the time goes as a
flame graph, tells you what got slower between two runs without crying wolf
over noise, and comes with measurements of how accurate it really is.**

sampleprof is a background thread that photographs every thread's call stack
about 100 times a second, plus the tools to read the photographs: a
top-functions table, folded stacks, a self-contained interactive flame graph,
and a statistical diff with a CI gate. About 2,500 lines of Python, **no
runtime dependencies and no native code**, so it runs the same on Linux, macOS
and Windows.

[![CI](https://github.com/IamSaketKukatkar/sampleprof/actions/workflows/ci.yml/badge.svg)](https://github.com/IamSaketKukatkar/sampleprof/actions/workflows/ci.yml)

## Why this exists

"The service got slower after Tuesday's deploy" is one of the most common
performance questions, and the usual tools answer it badly:

* A **tracing** profiler such as `cProfile` runs extra code on every function
  call. That slows the program a lot, and unevenly: code made of many small
  calls is slowed far more than code that sits in one loop or in C. So the
  tool changes the thing it is measuring (numbers below).
* A **sampling** profiler looks at the program from time to time instead. It
  is cheap, but its answer is an estimate. Run it twice on the same code and
  every number moves a little. If you compare two profiles by eye, you cannot
  tell a real regression from that wobble.

So this project has three parts:

1. **A sampler** that is cheap enough to leave on.
2. **A diff** that uses a statistical test, so a change is only called a
   regression when it is bigger than the run's own noise, and can fail a CI
   job (`--fail-above`).
3. **Proof.** Profilers are easy to write and easy to get subtly wrong, and
   "it printed plausible numbers" proves nothing. So the repository contains
   programs whose real time split is known, and reports how close the
   profiler gets, including the cases where it is badly wrong.

## Quick start

```bash
pip install -e .                      # Python 3.11+, nothing else needed

# 1. Profile a script (or: sampleprof run -m package.module)
sampleprof run --out before.json my_script.py --its --own --args

# 2. Read it
sampleprof top before.json            # hottest functions, self and total time
sampleprof flame before.json          # writes flame.html, open it in a browser
sampleprof folded before.json         # text for flamegraph.pl / speedscope

# 3. Change the code, profile again, ask what got slower
sampleprof run --out after.json my_script.py --its --own --args
sampleprof diff before.json after.json --html diff.html

# 4. In CI: exit code 1 if any function's share of time grew by more than
#    2 percentage points and the change is statistically significant
sampleprof diff before.json after.json --fail-above 2
```

Or from code:

```python
import sampleprof

with sampleprof.profile(rate=100) as session:
    do_the_work()

session.result.save("profile.json")
```

## Real results

Everything below was measured on **24 Dec 2026** on a **MacBook with an Apple
M5 (10 cores), macOS 26.6, CPython 3.12.16**. The raw output of every run is
in [`docs/results/`](docs/results/).

**Read this first: most of these runs were made on a busy machine.** For
sections 1, 2 and 4 and for the worked example, other CPU-heavy jobs were
running on the laptop the whole time (load average between 20 and 56 on 10
cores; each results file records it). That has three effects. Wall-clock
timings are noisy. The sampler often achieved 50 to 80 samples a second
instead of the 100 asked for. And programs took longer than their CPU time.
It does **not** spoil the accuracy results, because each workload measures
its own true split with a clock *in the same run* the profiler watched.

It would spoil timings, so the three timing benchmarks (overhead in
section 3, the GIL hand-over measurement quoted there, and the reading
commands in section 5) were measured again later the same day,
2026-12-24, with nothing else running: the 1-minute load average was 2.1,
1.3 and 1.5 at the start of those three runs and between 1.5 and 2.6 when
checked during the ten-minute overhead run. The laptop was on battery and in
Low Power Mode, so absolute times may be better when plugged in. Those
sections show the idle-machine numbers. No run was repeated to pick a nicer
result: each of the three was run once on the idle machine and that run is
what is shown.

### 1. Accuracy against a known answer

`benchmarks/workloads/` contains small programs built so that the real split
of time between their functions is known. Each one also times its own
functions with `time.perf_counter`, and that self-measured split of the same
run is the "truth" column. Every row is **30 separate runs of about 3
seconds** at 100 Hz (about 300 samples each) unless it says otherwise.
"sampleprof" is the mean of the 30 reported shares with a 95 % confidence
interval; "typical miss" is the average distance from the truth of a *single*
run; all in percentage points.

| workload | function | truth | sampleprof | typical miss of one run | worst run | plain sample counts instead |
|---|---|---|---|---|---|---|
| **ratio3**: three functions spin 50/30/20 | `burn_a` | 50.00 | 49.79 ± 0.96 | 1.97 | 5.92 | 49.70 |
| | `burn_b` | 30.00 | 30.43 ± 0.88 | 1.88 | 5.99 | 30.25 |
| | `burn_c` | 20.00 | 19.65 ± 0.97 | 1.96 | 7.22 | 19.90 |
| ratio3 at 10 Hz (30 samples) | `burn_a` | 47.45 | 45.38 ± 3.85 | 7.98 | 26.18 | 45.45 |
| ratio3 at 1000 Hz, `--gil-interval 0.0005` (about 2,100 samples) | `burn_a` | 48.06 | 48.02 ± 1.16 | **0.24** | 0.61 | 48.97 (typical miss 1.87) |
| **nested**: `outer` spins 30 %, then calls `inner` | `outer` self | 32.05 | 31.09 ± 1.16 | 1.86 | 5.56 | 31.15 |
| | `inner` self | 67.90 | 68.75 ± 1.16 | 1.81 | 5.30 | 68.62 |
| | `outer` total | 100.00 | 99.86 ± 0.08 | 0.14 | 0.76 | 99.76 |
| **idle_threads**: 1 spinning thread, 3 blocked; wall mode | each thread | 25.00 | 24.89 to 24.99 | 0.06 to 0.13 | 0.59 | 24.84 to 24.95 |
| same, `--mode cpu` | spinning one | 100.00 | 99.99 ± 0.02 | 0.01 | 0.25 | 99.97 |
| | the 3 blocked | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| **lockstep**: a 2 ms spike every 10 ms; jitter on (default) | `spike` | 19.78 | 19.36 ± 1.51 | 1.65 | 8.30 | 19.48 |
| same, `--no-jitter` | `spike` | 20.13 | 19.70 ± 2.01 | **3.33** | 12.96 | 19.95 |
| **gil_hog**: half Python, half one C call that holds the GIL | `c_work` | 52.46 | **58.24** ± 1.36 | 5.78 | 8.98 | **22.75** |
| **safepoint**: `hot` does all the work, `cold` does nothing | `hot` | 100.00 | **0.00** | 100.00 | 100.00 | 0.00 |
| | `cold` | 0.00 | **97.04** ± 0.20 | 97.04 | 97.96 | 97.05 |

What this says, good and bad:

* **For ordinary Python code the profiler is unbiased.** Over 30 runs the
  mean is within half a point of the truth for every function in `ratio3`,
  `nested`, `lockstep` and `idle_threads`.
* **One short profile is only as good as its sample count.** A 3-second
  profile (300 samples) is typically 2 points off and was once 7 points off.
  With 30 samples it is typically 8 points off. With about 2,100 samples it is
  0.24 points off. If you need to see a 1-point difference, a 3-second
  profile cannot show it; `sampleprof diff` exists so you do not have to do
  that arithmetic in your head.
* **Self and total time are both right** (`nested`), and so are multiple
  threads and the idle filter on this benchmark (`idle_threads`).
* **Random intervals matter, a little.** On a program with a 10 ms rhythm,
  both settings are right on average, but without jitter a single run's error
  doubled (3.33 against 1.65 points). The textbook failure, where a fixed-rate
  sampler sees the same phase every time, did not happen, because waiting for
  the GIL adds its own irregular delay.
* **Time weighting beats counting when C code holds the GIL, but is not
  exact.** Truth 52 %; counting samples says 23 %; time weighting says 58 %.
  The remaining 6 points are a real bias: the late sample also takes the few
  milliseconds of Python that ran just before the C call started. Lowering the
  switch interval to 0.5 ms did not remove it (48.2 % measured against 43.5 %
  true in that run; see the results file).
* **Safepoint bias is real and can be total.** In `safepoint.py`, `hot`
  squares a huge integer: one bytecode instruction, sized to run for about
  20 ms. CPython does not hand over the GIL in the middle of an instruction,
  and the next place where it does turns out to be the entry of the next
  function called, which is `cold`. So every sample finds the program
  standing at the start of `cold`, and the profile says `cold` took 97 % and
  `hot` took 0 %.
  This is Listing 1 of the Mytkowicz paper reproduced in Python. A profiler
  that reads the process from outside would not make this mistake.
  sampleprof cannot avoid it; it can only tell you.

### 2. Against cProfile, and against a stopwatch, on real code

Four workloads from the standard library, each run on the standard library's
own source code as input: **json** (pretty-print, parse and re-encode the
syntax trees of 1.8 MB of source as one JSON document), **regex** (compile
12,500 patterns, then substitute and search 4.7 MB of text), **ast** (parse,
walk, visit and unparse 3.5 MB of source), **difflib** (line and character
diffs of 131 files, 101,000 lines).

Each workload is made of 2 to 4 phase functions. A third run with *no*
profiler puts a stopwatch around each phase; that is the truth. Then:
sampleprof's **total** time for the phase function (100 Hz, about 1,650 to
2,250 samples per workload) and cProfile's **cumulative** time for it.

| workload | phase | stopwatch (truth) | sampleprof | cProfile |
|---|---|---|---|---|
| json | `json_encode_pretty` (pure Python) | 83.5 % | 80.5 % | 96.8 % |
| | `json_decode` (C) | 9.6 % | 10.8 % | 1.9 % |
| | `json_encode_compact` (C) | 5.7 % | 5.9 % | 1.2 % |
| regex | `regex_compile_many` (pure Python) | 63.1 % | 61.7 % | 85.6 % |
| | `regex_substitute` (C + callback) | 19.7 % | 19.4 % | 7.8 % |
| | `regex_find_all` (C) | 17.2 % | 18.9 % | 6.6 % |
| ast | `ast_parse` (C) | 28.7 % | 33.9 % | 9.9 % |
| | `ast_walk_count` | 17.8 % | 15.4 % | 28.7 % |
| | `ast_visit` | 17.8 % | 17.1 % | 21.0 % |
| | `ast_unparse` | 32.3 % | 31.3 % | 39.2 % |
| difflib | `difflib_unified` | 66.5 % | 67.2 % | 61.4 % |
| | `difflib_char_level` | 33.4 % | 32.7 % | 38.6 % |
| **average miss over the 12 phases** | | | **1.5 points** (worst 5.2) | **10.0 points** (worst 22.5) |

At the level of individual functions there is no stopwatch, so the two tools
can only be compared with each other (self time; cProfile's separate rows for
C functions are added to the Python function that called them, since the
sampler cannot see C functions):

| workload | same hottest function? | top-3 in common | top-10 in common | rank correlation (functions over 1 %) |
|---|---|---|---|---|
| json | yes | 2 of 3 | 6 of 10 | 0.50 (8 functions) |
| regex | **no** | 1 of 3 | 6 of 10 | 0.40 (23) |
| ast | **no** | 2 of 3 | 8 of 10 | 0.74 (17) |
| difflib | yes | 2 of 3 | 7 of 10 | 0.42 (12) |

That is weak agreement, and the stopwatch table says most of the blame
belongs to the tracer. **Why a sampler and a tracer disagree:**

1. **The tracer slows different code by different amounts.** cProfile runs a
   hook on every call and return. Pure-Python code made of many small calls
   gets several times slower; one long C call does not get slower at all. So
   under cProfile the Python-heavy phases swell and the C phases shrink:
   `ast_parse` is really 28.7 % of the run, cProfile reports 9.9 %. For `ast`
   the two tools do not even agree on the hottest function: sampleprof says
   `ast.parse` (33.9 %), cProfile says `iter_fields` (11.8 %) and puts
   `parse` at 9.9 %. The stopwatch sides with the sampler.
2. **The sampler blames the wrong function at safepoints.** In `regex`,
   `re.sub` runs its matching loop in C and calls a tiny Python callback,
   `_shout`, for every match. Entering `_shout` is the only place inside that
   loop where the GIL can change hands, so the sampler finds the program in
   `_shout` again and again: sampleprof gives `_shout` 18.4 % and `sub` 1.0 %;
   cProfile gives `_shout` 0.6 % and `sub` 7.3 %. Here cProfile's split is the
   believable one. Note that sampleprof's *total* for the phase is right
   (19.4 % against 19.7 %): the time is in the right subtree, on the wrong
   leaf. This is the `safepoint` benchmark happening in real code.
3. **C calls that hold the GIL are over-credited by the sampler** by a few
   points (`ast_parse`: 33.9 % against 28.7 %), as in `gil_hog` above.
4. **They do not even measure the same thing.** cProfile measures time
   between call and return events, including its own bookkeeping. sampleprof
   estimates where the program was at random-ish moments. With about 2,000
   samples, a function that really takes 5 % can easily read 4 % or 6 %.
5. **Some differences are unexplained.** In `json`, the two recursive
   generator functions of the encoder are 68.5 % / 8.9 % for sampleprof and
   53.5 % / 32.6 % for cProfile. No stopwatch can be put between them, so
   this README does not claim to know which is closer.

The practical reading: use the sampler to find *which part of the program* is
slow (it was within 1.5 points of the stopwatch on average), and be careful
about the exact leaf function when C code calls back into Python.

### 3. Overhead

Each of the four workloads was run **15 times per row**, in a fresh
interpreter each time, in shuffled order. Overhead is the ratio to "no
profiler", with a 95 % bootstrap interval. "CPU" is `time.process_time()` for
the whole process, so it includes the sampler thread's own work.

| workload | condition | CPU seconds | CPU overhead (95 % interval) | wall overhead (95 % interval) | rate got |
|---|---|---|---|---|---|
| json | no profiler | 1.124 | | | |
| | sampleprof 10 Hz | 1.128 | +0.4 % [-0.1, +0.9] | +0.4 % [-0.2, +0.9] | 10 Hz |
| | **sampleprof 100 Hz (default)** | 1.128 | **+0.4 % [-0.2, +0.9]** | +0.3 % [-0.2, +0.9] | 79 Hz |
| | sampleprof 1000 Hz asked | 1.133 | +0.9 % [+0.3, +1.5] | +0.8 % [+0.1, +1.5] | 101 Hz |
| | 1000 Hz, `--gil-interval 0.0005` | 1.166 | +3.7 % [+3.1, +4.5] | +3.0 % [+2.3, +3.8] | 788 Hz |
| | cProfile | 5.532 | **+392.3 % [+389.4, +395.4]** | +392.7 % [+389.5, +396.2] | |
| regex | no profiler | 0.949 | | | |
| | sampleprof 10 Hz | 0.956 | +0.7 % [+0.4, +1.0] | +0.7 % [+0.4, +1.0] | 10 Hz |
| | **sampleprof 100 Hz (default)** | 0.967 | **+1.8 % [+1.3, +2.5]** | +1.7 % [+1.2, +2.3] | 80 Hz |
| | sampleprof 1000 Hz asked | 0.967 | +1.9 % [+1.5, +2.2] | +1.7 % [+1.4, +2.1] | 102 Hz |
| | 1000 Hz, `--gil-interval 0.0005` | 0.994 | +4.7 % [+4.4, +4.9] | +3.9 % [+3.6, +4.1] | 791 Hz |
| | cProfile | 2.725 | **+187.1 % [+185.9, +188.2]** | +187.1 % [+185.9, +188.2] | |
| ast | no profiler | 1.013 | | | |
| | sampleprof 10 Hz | 1.016 | +0.3 % [-0.1, +0.6] | +0.2 % [-0.1, +0.6] | 10 Hz |
| | **sampleprof 100 Hz (default)** | 1.023 | **+1.0 % [+0.6, +1.4]** | +0.8 % [+0.5, +1.2] | 97 Hz |
| | sampleprof 1000 Hz asked | 1.021 | +0.9 % [+0.6, +1.2] | +0.7 % [+0.4, +1.0] | 114 Hz |
| | 1000 Hz, `--gil-interval 0.0005` | 1.054 | +4.1 % [+3.5, +4.7] | +3.3 % [+2.7, +4.0] | 735 Hz |
| | cProfile | 3.153 | **+211.4 % [+210.2, +212.5]** | +211.3 % [+210.1, +212.5] | |
| difflib | no profiler | 0.673 | | | |
| | sampleprof 10 Hz | 0.690 | +2.5 % [+1.2, +4.1] | +2.4 % [+1.2, +4.0] | 10 Hz |
| | **sampleprof 100 Hz (default)** | 0.689 | **+2.3 % [+1.7, +3.0]** | +2.2 % [+1.6, +2.9] | 99 Hz |
| | sampleprof 1000 Hz asked | 0.690 | +2.5 % [+2.0, +3.0] | +2.3 % [+1.9, +2.8] | 125 Hz |
| | 1000 Hz, `--gil-interval 0.0005` | 0.712 | +5.8 % [+5.1, +6.7] | +4.9 % [+4.2, +5.8] | 997 Hz |
| | cProfile | 1.810 | **+168.8 % [+167.7, +170.0]** | +168.8 % [+167.7, +170.0] | |

How to read it, honestly:

* **The default 100 Hz costs between +0.4 % and +2.3 % CPU**, and the
  wall-clock figure is the same to within 0.2 points (+0.3 % to +2.2 %). One
  of the four intervals (`json`) includes zero; the other three do not, so
  the cost is small but real. The sampler thread itself used about 25 to 30
  microseconds of CPU per sample, which at 100 samples a second would be
  about 0.3 % of one core. The measured overhead is larger than that on
  three workloads; the rest is presumably the cost of handing the GIL back
  and forth, which was not measured separately.
* **cProfile costs +169 % to +392 % CPU** on the same workloads, and it does
  not slow everything equally, which is what bent its percentages in
  section 2.
* **`--gil-interval 0.0005` costs +3.7 % to +5.8 % CPU.** That is the price
  of 735 to 997 samples a second.
* **`difflib` costs about the same at every rate**: +2.5 % at 10 Hz, +2.3 %
  at 100 Hz and +2.5 % when asking for 1000 Hz. It is the shortest workload
  (0.67 s), so this looks like a fixed cost rather than a cost per sample.
  That was not investigated.
* **Wall-clock and CPU overhead agree on an idle machine.** Every wall-clock
  interval for sampleprof is less than 3 points wide and no row shows the
  profiled program finishing sooner than the unprofiled one.
* An earlier run of the same benchmark on a busy machine (load average 21.7
  at the start, the four workloads measured at the same time as each other)
  is kept as
  [`overhead_busy_machine.txt`](docs/results/overhead_busy_machine.txt) to
  show what load does to this measurement. Its CPU-time figures are close
  to the ones above (100 Hz: -1.6 % to +1.5 %; cProfile: +160 % to +440 %),
  but its wall-clock intervals are 29 to 71 points wide for sampleprof and
  some rows show the profiled program finishing *sooner* than the unprofiled
  one. Its "no profiler" CPU times are also 49 % to 94 % higher than on the
  idle machine (`json`: 1.678 s against 1.124 s). A wall-clock overhead
  figure for a sampling profiler needs a quiet machine.
* **Asking for 100 Hz gave 79 to 99 Hz**, and asking for 1000 Hz gave 101 to
  125 Hz. That is the GIL ceiling explained below.
  `benchmarks/gil_latency.py`, also run on the idle machine, measured a
  sleeping thread waking 6.6 ms late (median) against a spinning main thread
  at the default 5 ms switch interval, which came to 124 wake-ups a second,
  and 1.3 ms late (443 a second) at 0.5 ms.

### 4. Does the diff tell real changes from noise?

`benchmarks/diff_validation.py` checks the diff the same way the profiler was
checked: against a known answer. **A/A**: profile the same unchanged program
many times and diff every pair; anything flagged is a false alarm. **A/B**:
make exactly one function (`step_c` in `knob.py`) slower by a known factor and
see whether `diff` flags it, and whether it flags anything else. Default
settings throughout (alpha 0.01).

| | short profiles (about 3 s, about 300 samples; 12 per group) | long profiles (about 3,800 samples; 8 per group) |
|---|---|---|
| A/A `knob.py`: false alarms / function tests | 0 / 396 | 0 / 168 |
| A/A `ast` workload | 1 / 1,875 | 0 / 643 |
| A/A `json` workload | 0 / 462 | 0 / 196 |
| largest raw change between two identical runs | 14.8 points | 5.5 points |
| A/B `step_c` 1.1x slower (true change +1.6 points): pairs flagged | 0 / 144 | 0 / 64 |
| A/B 1.25x slower (+3.8 points) | 0 / 144 | 4 / 64 |
| A/B 1.5x slower (+7.3 points) | 0 / 144 | 46 / 64 |
| other functions wrongly flagged slower in A/B | 0 | 0 |

* **It almost never cries wolf**: 1 false alarm in 3,740 tests, even though
  two identical 3-second runs differed by up to 14.8 points in a single
  function's raw share. A gate that failed on raw differences would be
  useless; this is the reason the statistical test exists.
* **It is not sensitive, and that is a real weakness.** With 3-second
  profiles it missed every regression, including a +7.3 point one. With
  profiles of about 3,800 samples it caught the +7.3 point change in 72 % of
  pairs, the +3.8 point change in 6 % and the +1.6 point change never. In
  practice: `--fail-above` will not fail a build by accident, but to catch a
  regression of a few points you need profiles with thousands of samples, and
  a pass does not prove nothing got slower. The busy machine made the time
  slices noisier than they would be on a quiet CI runner, which hurts
  sensitivity; how much was not measured.
* A function that goes from nothing to something is the easy case, because
  its "before" slices are all exactly zero. That is the example below.

### 5. Speed of the reading commands

On a synthetic 28 MB profile (200,000 distinct stacks, 12 frames deep, 3,000
functions; best of 3):

| command | seconds | stacks per second |
|---|---|---|
| `top` | 2.02 | 98,877 |
| `folded` | 2.14 | 93,462 |
| `flame` (writes a 35 kB page) | 7.48 | 26,753 |
| `diff` (file against itself) | 3.09 | 64,686 |

Real profiles are far smaller: the 20-second example below is a 61 kB file
with a few hundred distinct stacks.

### 6. A real run, start to finish

The `ast` workload (parse, walk, visit and unparse 3.5 MB of the standard
library's own source, three times over), profiled on 24 Dec 2026 on the
machine above:

```console
$ sampleprof run --out before.json benchmarks/_child.py ast none --loops 3
sampleprof: 1044 samples over 20.61 s, wall mode, 100 Hz asked, 50.7 Hz got, Python 3.12.16 on darwin; wrote before.json
sampleprof: note: asked for 100 Hz but got 50.652 Hz. A sample can only be taken when the interpreter lets the sampler thread run (on standard builds: when it gets the GIL from your program). Try --gil-interval 0.0005, or a lower --rate. Results are still valid: every sample is weighted by the time it stands for.

$ sampleprof top before.json --limit 6
1044 samples over 20.61 s, wall mode, 100 Hz asked, 50.7 Hz got, Python 3.12.16 on darwin
  self%       self s  total%       total s  function
  34.2%        7.040   34.2%         7.040  parse (python3.12/ast.py:34)
  11.9%        2.460   46.6%         9.606  NodeVisitor.visit (python3.12/ast.py:403)
   8.9%        1.840    8.9%         1.840  iter_fields (python3.12/ast.py:257)
   7.2%        1.478   12.2%         2.513  iter_child_nodes (python3.12/ast.py:269)
   4.9%        1.018    4.9%         1.018  _Unparser._str_literal_helper.<locals>.escape_char (python3.12/ast.py:1186)
   4.0%        0.821   14.9%         3.071  NodeVisitor.generic_visit (python3.12/ast.py:409)
... 113 more functions (use --limit 0 to show all)
```

(The program used 6.0 s of CPU and took 19.3 s of wall-clock time because the
machine was busy; a wall-mode profile counts all of it. File paths in the
output are shortened and the workload's own output line is left out.)

Then the same program with a deliberately wasteful function switched on
(`SAMPLEPROF_DEMO_REGRESSION=1` makes one visitor method do pointless string
work), and the diff as a CI gate:

```console
$ SAMPLEPROF_DEMO_REGRESSION=1 sampleprof run --out after.json benchmarks/_child.py ast none --loops 3
sampleprof: 1225 samples over 24.11 s, wall mode, 100 Hz asked, 50.8 Hz got, Python 3.12.16 on darwin; wrote after.json

$ sampleprof diff before.json after.json --limit 8 --fail-above 2 --html diff.html
Change in self-time share, after minus before (tested 27 functions at or above 0.5% share, alpha 0.01 after Benjamini-Hochberg)
  before    after    change   q-value  verdict    function
  34.16%   28.31%    -5.85       0.12  noise      parse (python3.12/ast.py)
   0.00%    4.61%    +4.61     0.0025  SLOWER     _wasteful_visit_name (benchmarks/stdlib_workloads.py)
   7.17%    5.18%    -1.99       0.67  noise      iter_child_nodes (python3.12/ast.py)
   3.47%    1.63%    -1.84       0.57  noise      _Unparser.traverse (python3.12/ast.py)
   8.93%   10.71%    +1.78       0.69  noise      iter_fields (python3.12/ast.py)
   2.12%    3.46%    +1.34       0.69  noise      walk (python3.12/ast.py)
   0.33%    1.15%    +0.83       0.69  noise      property.__get__ (python3.12/enum.py)
  11.94%   12.64%    +0.70       0.83  noise      NodeVisitor.visit (python3.12/ast.py)
1 function(s) significantly up, 0 significantly down
sampleprof: FAIL: 1 function(s) grew by more than 2 points: _wasteful_visit_name (benchmarks/stdlib_workloads.py) (+4.61)
$ echo $?
1
```

The biggest raw change in that table is `parse` at -5.85 points, and the diff
correctly calls it noise: its share swings that much from slice to slice
within one run. The one function that was really changed is the only one
flagged.

## How it works, step by step

1. `sampleprof run script.py` starts one extra thread, the sampler, and then
   runs your script as `__main__` (with `runpy`), with `sys.argv` set the way
   Python would set it.
2. The sampler sleeps for one interval. At the default 100 Hz that is 10 ms,
   stretched or shrunk at random by up to 30 % each time.
3. It wakes up and calls `sys._current_frames()`, which returns the innermost
   frame of every thread. For each thread it follows the `f_back` links to the
   outermost caller. That list of functions is one **stack sample**.
4. It measures how long it has been since the previous sample. That gap is
   the sample's **weight**. Usually every gap is about 10 ms and this is the
   same as counting samples. When the sampler was held up, the late sample
   stands for all the time it took to arrive (see "Two ways to count" below).
5. It stores the sample as a tuple of numbers and goes back to sleep. Names,
   file paths and totals are worked out once, when the program ends.
6. When the program ends, sampleprof removes its own frames from the stacks
   and writes the profile as JSON: a table of functions, a table of distinct
   stacks with their sample counts and seconds, and the same seconds split
   into up to 20 consecutive time slices.
7. `top` adds up **self time** (the function was the innermost frame) and
   **total time** (it was anywhere on the stack). `flame` merges stacks that
   start the same way into a tree and draws it. `folded` prints one line per
   stack.
8. `diff` takes two profiles. For each function it has up to 20 "share of
   time in this slice" numbers from each profile, and it asks with Welch's
   t-test whether the two groups differ by more than their own spread. All
   p-values are corrected together (Benjamini-Hochberg), because testing 50
   functions at the 1 % level would otherwise produce a false alarm every
   other run.

### Why the sampling rate tops out

Standard CPython lets only one thread run Python code at a time (the GIL).
The sampler is a Python thread, so to take a sample it has to *get* the GIL
from your program, and a running thread only gives it up after the "switch
interval", 5 ms by default. Measured on the test machine, the hand-over took
about 6.6 ms. So against a busy single-threaded program the sampler cannot
take much more than about 120 samples a second, whatever rate you ask for.
`sampleprof run` tells you the rate it actually achieved, and prints a note
if it is well below what you asked for.

`--gil-interval 0.0005` lowers the switch interval while profiling, which
raises the ceiling (measured: 735 to 997 Hz achieved when asking for 1000 on an idle machine,
410 to 680 Hz on a busy one)
at the price of more overhead (table above). It changes how often your own
threads switch too, so it is off unless you ask for it.

### Two ways to count

Imagine a C function that runs for 50 ms without releasing the GIL. Five
samples were due in that time, but the sampler could not run; it gets in once,
late, at the end. Counting samples gives that function 1. sampleprof instead
gives each sample the time since the previous one, so the late sample gets
its 50 ms. Both numbers are stored; every command takes
`--weight time` (default) or `--weight samples`. The accuracy table shows
what each gets right and wrong.

### `--mode cpu`: an honest heuristic

`wall` mode (the default) records every thread on every sample, including
threads that are asleep or waiting for the network. That is what you want for
"why is this request slow?". `cpu` mode leaves out threads that look blocked,
for "what is burning CPU?".

"Look blocked" is a guess. Without native code there is no way to ask the
operating system whether a thread is running. sampleprof looks at the
innermost Python frame: if it is one of a short list of standard-library
waiting functions (`Condition.wait`, `selectors` `select`, ...) or it is
paused on a call to a name like `sleep`, `acquire` or `recv`, the thread is
called idle. A blocking call it does not know about is counted as busy, and a
CPU-heavy function that happens to be named `sleep` would be hidden. On a
standard (GIL) build, a thread that is waiting for the GIL also counts as
busy. On the benchmark made for this (one spinning thread, three blocked in
three different ways) it gets the right answer; that is one benchmark, not a
proof.

## Design decisions and trade-offs

* **In-process, pure Python.** No compiler, no special permissions, works
  inside containers where attaching to another process is forbidden, and the
  whole thing can be read in an afternoon. The cost is everything in
  "Limitations": the sampler shares the GIL with the program it measures.
  Out-of-process profilers do not have that problem and are the better tool
  when you can use them.
* **Time-weighted samples** instead of plain counts. Measured to be far closer
  when C code holds the GIL, equal otherwise, and it makes the totals add up
  to real seconds. It over-credits a blocking call by up to roughly one GIL
  switch interval, which the accuracy table shows.
* **Randomised intervals.** A sampler ticking exactly every 10 ms can fall
  into step with a program that also does something every 10 ms. The fix, a
  random offset on each interval, is from the Mytkowicz paper (their
  proof-of-concept used 10 ms plus or minus 3 ms; so does this). Measured
  effect below.
* **Function-level, not line-level.** A stack is a list of functions. This
  keeps profiles small and comparable between versions of the code (the diff
  matches functions by name and file, not line number). You do not learn
  which line inside a function is hot.
* **The diff compares shares, not seconds.** Two runs rarely do the same
  amount of work, so absolute seconds are not comparable; each function's
  fraction of the run is. The catch: when one function grows, every other
  function's share shrinks a little even though it did not change. Read the
  red rows first.
* **Time slices as the noise estimate.** Neighbouring samples are not
  independent, so a textbook test on raw sample counts is overconfident.
  Comparing slice-to-slice spread is cruder but honest about that. The cost:
  a program with long distinct phases has a large spread and the test becomes
  cautious (it misses small changes rather than inventing them).
* **The gate refuses to guess.** If a profile is too short to test (under
  about 75 samples), `--fail-above` exits with a usage error instead of
  silently passing or failing.
* **One HTML file, no network.** The flame graph page loads nothing. Function
  names and paths are hostile input (anyone can name a function
  `</script>...`), so the data sits in a non-executable JSON block with `<`,
  `>`, `&` escaped, the script only writes `textContent`, and a
  Content-Security-Policy allows exactly the page's own script and style by
  SHA-256 hash.

## How this relates to existing tools and writing

What this project follows (every link below was opened and read while
building it, on 24 Dec 2026):

* **Flame graphs and the folded-stack format** are Brendan Gregg's.
  [Flame Graphs](https://www.brendangregg.com/flamegraphs.html) explains the
  picture: each box is a function, width is how often it was on the stack, and
  the x-axis is *not* time, it is sorted to merge equal frames.
  [CPU Flame Graphs](https://www.brendangregg.com/FlameGraphs/cpuflamegraphs.html)
  is where the advice to sample at 99 Hz rather than 100 comes from, "to avoid
  sampling in lockstep with other activity". The
  [FlameGraph repository](https://github.com/brendangregg/FlameGraph) defines
  by example the text format `sampleprof folded` writes and reads:
  `frame;frame;frame count`.
* **Differential flame graphs**:
  [Brendan Gregg's 2014 post](https://www.brendangregg.com/blog/2014-11-09/differential-flame-graphs.html).
  sampleprof draws widths from the "after" profile and colours red/blue by
  change, as described there. The post's known weakness is that code which
  vanished has no width to colour; sampleprof keeps both profiles in one tree
  and has a button to switch widths to "before".
* **Safepoint bias**: Mytkowicz, Diwan, Hauswirth and Sweeney,
  ["Evaluating the Accuracy of Java Profilers"](https://plv.colorado.edu/papers/mytkowicz-pldi10.pdf)
  (PLDI 2010). They showed four Java profilers disagreeing about the hot
  method because all of them could only sample at "yield points", and that
  "to be correct, a sampling-based profiler must collect samples randomly".
  sampleprof has the same structural problem (it can only sample where
  CPython hands over the GIL) and `benchmarks/workloads/safepoint.py` is their
  Listing 1 rewritten for Python. The result is in the accuracy table.
* **`sys._current_frames()`** is documented in the
  [`sys` module docs](https://docs.python.org/3/library/sys.html), with the
  warning that it is "for internal and specialized purposes only". The
  [`profile`/`cProfile` docs](https://docs.python.org/3/library/profile.html)
  describe the difference between deterministic and statistical profiling.

Where it falls short of the real thing:

| | sampleprof | [py-spy](https://github.com/benfred/py-spy) | [Austin](https://github.com/P403n1x87/austin) | [`profiling.sampling`](https://docs.python.org/3.15/library/profiling.sampling.html) (Python 3.15) |
|---|---|---|---|---|
| Where the sampler runs | inside your process, as a Python thread | another process (Rust), reads your process's memory | another process (C), reads memory | another process, reads memory |
| Needs the GIL to sample | **yes** | no | no | no |
| Samples tied to bytecode boundaries | **yes** | no | no | no |
| Attach to a running process | **no** | yes | yes | yes |
| Native (C) frames | **no** | yes, with `--native` (Linux, and Windows x86-64) | listed as a feature | not stated in the page read |
| Knows if a thread is really on-CPU | **no**, name-based guess | yes, asks the OS on Linux/macOS | not stated in the page read | yes, `--mode cpu` |
| Install | pure Python, no build | binary wheel | binary | ships with Python 3.15+ |
| Needs elevated permissions | no | root to attach by PID on Linux, always root on macOS, `SYS_PTRACE` in Docker | its README points to a compatibility page (not read) | root or equivalent on Linux, macOS and Windows |
| Built-in statistical diff with CI gate | yes | no | no | has a diff flame graph; no significance test described |

The table's claims about the other tools come from their own README or
documentation pages linked in the header. In short: those tools are better
profilers. What sampleprof adds is the noise-aware diff and gate, and a
profiler small enough to read and to test against ground truth. The reading
commands also accept folded-stack files, so a profile recorded by a better
sampler and converted to that format can be loaded by `top`, `flame` and
`diff` (without the significance test, which needs sampleprof's time
slices).

## Command reference and exit codes

```
sampleprof run [--rate HZ] [--mode wall|cpu] [--out FILE] [--no-jitter]
               [--gil-interval SECONDS] [--quiet] (script.py | -m module) [args...]
sampleprof top PROFILE [--limit N] [--sort self|total] [--weight time|samples] [--json]
sampleprof folded PROFILE [--out FILE] [--weight time|samples] [--threads]
sampleprof flame PROFILE [--out FILE] [--title T] [--weight ...] [--threads] [--min-percent P]
sampleprof diff BEFORE AFTER [--metric self|total] [--alpha A] [--min-share PCT]
               [--limit N] [--fail-above POINTS] [--html FILE] [--json]
```

`PROFILE` is a sampleprof JSON file or a folded-stack text file. `--out -`
writes to standard output.

| exit code | meaning |
|---|---|
| 0 | success (for `diff`: nothing crossed the `--fail-above` line) |
| 1 | `diff --fail-above`: at least one function grew by more than the threshold, significantly |
| 2 | usage error, unreadable or malformed input, or a gate asked of profiles too short to test |
| 130 | interrupted with Ctrl-C |

`sampleprof run` is the exception: it exits with **the profiled program's own
exit code** (0, the value given to `sys.exit`, 1 after an uncaught exception,
130 after Ctrl-C), so wrapping a command does not change what a script or CI
job sees. The profile is written in all of those cases. Errors are one plain
line on stderr; the only traceback you will see is your own program's.

## Limitations

* **Safepoint bias.** Samples are taken where CPython hands over the GIL
  (function entry, loop back-edges, after some calls), not at random
  instants. Time can be blamed on the next function to reach such a point
  instead of the one that used it. The `safepoint` benchmark above is the
  worst case and it is bad: about 0 % reported for a function that used about
  100 %. The `regex` workload shows the same effect in real code.
* **C code is invisible.** There are no native stacks. Time in a C function
  (a `re` match, `json` C encoder, NumPy) is shown on the Python function
  that called it. C code that *releases* the GIL (I/O, `time.sleep`, much of
  NumPy) is sampled on time; C code that holds it delays the sampler and is
  over-credited by up to about one GIL switch interval per call.
* **The rate is capped** near 120 Hz for CPU-bound code unless
  `--gil-interval` is lowered, which costs speed.
* **`cpu` mode is a name-based guess**, explained above.
* **In-process only.** It cannot attach to a running program, it only sees
  the process it was started in (not child processes, so not
  `multiprocessing` workers), and a program stuck inside C code holding the
  GIL cannot be sampled at all until it lets go.
* **The diff's test only knows about noise within one run.** It cannot know
  that the second run was on a busier machine. It compares shares, so a
  uniform slowdown of everything is invisible to it. Functions are matched by
  name and file path, so a renamed or moved function looks like one that
  vanished and one that appeared.
* **No line numbers within functions, no `asyncio` task awareness, no memory
  profiling.**
* **Free-threaded builds are barely tested.** The test suite passes on
  CPython 3.15 free-threaded and three ground-truth workloads were run on it
  once (same biases, lower achieved rate). No accuracy or overhead numbers
  were collected there, so treat it as unsupported.
* **Tested on one machine.** Every number here is from one Apple-silicon
  laptop running macOS. CI runs the tests on Linux, macOS and Windows, but
  the accuracy and overhead figures were not re-measured there. Windows'
  coarser timer (about 15 ms) will lower the achievable rate.
* `sys._current_frames()` is a CPython implementation detail; other Python
  implementations are not supported.

## Project layout

```
sampleprof/
  sampler.py     the sampling thread, time weighting, building the profile
  idle.py        the "is this thread blocked?" heuristic for cpu mode
  model.py       Profile / Stack / Frame and the validated JSON format
  analyze.py     self/total per function, call tree, folded stacks in and out
  stats.py       t-test, Benjamini-Hochberg, confidence intervals (stdlib only)
  diff.py        comparing two profiles
  html.py        the flame graph page and its Content-Security-Policy
  report.py      text and JSON tables
  runner.py      running a script or module under the sampler
  fileio.py      size-capped reads, atomic writes
  cli.py         the command line
benchmarks/
  workloads/     programs whose true time split is known
  stdlib_workloads.py   json / re / ast / difflib workloads on the stdlib's own source
  accuracy.py  vs_cprofile.py  overhead.py  diff_validation.py
  gil_latency.py  throughput.py
docs/
  WALKTHROUGH.md every file and key function explained, plus interview questions
  results/       raw output (JSON and text) of every benchmark quoted above
tests/           206 tests; fixtures/ has a real captured profile
```

## Running tests

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q          # 206 tests, about 15 seconds
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/bandit -r sampleprof -ll
.venv/bin/pip-audit
```

The tests never touch the network. Tests that really sample use loose bounds
(an ordering, or "more than half"), because CI machines are noisy and Windows
timers are coarse. To regenerate the numbers in this README (about an hour):

```bash
.venv/bin/python benchmarks/accuracy.py
.venv/bin/python benchmarks/vs_cprofile.py
.venv/bin/python benchmarks/overhead.py
.venv/bin/python benchmarks/diff_validation.py
.venv/bin/python benchmarks/diff_validation.py --profiles 8 --knob-rounds 2700 \
    --loops 12 --jobs 6 --name diff_validation_long
.venv/bin/python benchmarks/gil_latency.py
.venv/bin/python benchmarks/throughput.py
```

The overhead table above comes from the plain `overhead.py` command: one
process, the four workloads one after another, about ten minutes. The
earlier busy-machine run kept in `overhead_busy_machine.*` used one
`overhead.py` process per workload running at the same time
(`--workloads NAME --parts DIR` four times, then `--from-parts DIR`).

## License

MIT, see [LICENSE](LICENSE).
