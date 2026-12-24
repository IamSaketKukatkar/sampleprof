# Test fixtures

| file | what it is |
|---|---|
| `captured_ast_workload.json` | **Real capture.** A profile recorded by `sampleprof` on 24 Dec 2026 (Python 3.12.16, macOS, 100 Hz) of the `ast` workload in `benchmarks/stdlib_workloads.py` at a reduced size. Only change: absolute path prefixes were replaced with `/usr/lib/python3.12` and `/work/benchmarks`. |
| `captured_ast_workload.folded` | The same capture exported with `sampleprof folded --weight samples`. |
| `synthetic_crlf.folded` | **Synthetic, hand-written.** Folded stacks with Windows (CRLF) line endings, a comment line and an emoji in a frame name. |

Every other profile used in the tests is built in code by `tests/conftest.py::make_profile` and is synthetic.
