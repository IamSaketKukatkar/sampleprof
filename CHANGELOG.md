# Changelog

## 0.1.0 - 2026-12-24

First release.

- In-process sampler: a background thread that records every thread's Python
  call stack through `sys._current_frames()`, about 100 times a second by
  default, with randomised intervals. No native code; Linux, macOS, Windows.
- Each sample is weighted by the time since the previous sample, so a C
  function that blocks the sampler is not under-counted.
- `wall` mode (all threads) and `cpu` mode (threads that look blocked are
  left out, by a documented heuristic).
- `sampleprof run script.py` / `sampleprof run -m module`, and a
  `with sampleprof.profile():` API.
- Outputs: JSON profile, folded stacks (flamegraph.pl format), top-functions
  table by self and total time, and a self-contained interactive flame graph
  (one HTML file, strict Content-Security-Policy, no external resources).
- `sampleprof diff before.json after.json`: ranked changes in each function's
  share of time, Welch's t-test over time slices with Benjamini-Hochberg
  correction, a differential flame graph, and a `--fail-above` gate for CI.
- Benchmarks with raw results in `docs/results/`: accuracy against programs
  with a known time split, ranking agreement with cProfile on standard
  library workloads, overhead at several sampling rates, and false-alarm and
  detection rates of the diff.
