# Bolt

A small, statically typed language that compiles to native x86-64 code for Linux and Windows.
The compiler has its own backend (no LLVM, no C transpiling). GCC is used only
to assemble and link. Requires Python 3.8+ and GCC.

On Windows, install MinGW-w64 GCC (for example through MSYS2, with
`pacman -S mingw-w64-ucrt-x86_64-gcc`), add its `bin` folder to PATH, then run:

    py boltc.py examples\\demo.bolt -o demo --run

Native Windows builds have not yet been run on a Windows machine.

    python3 boltc.py examples/demo.bolt -o demo --run
    python3 boltc.py prog.bolt --unchecked     # drop bounds checks
    python3 boltc.py prog.bolt -S              # inspect the assembly
    python3 tests/fuzz.py 600                  # differential tests
    python3 bench/run.py                       # benchmarks against GCC

## Language

    fn sum(a: [int]) -> int {
        let total = 0;                  // type inferred
        for i in 0..len(a) { total += a[i]; }
        return total;
    }
    fn main() {
        let a = new int[10];            // zero-initialised
        let i = 0;
        while i < 10 { a[i] = i * i; i += 1; }
        print(sum(a));
    }

- Types: `int` (64-bit, wrapping), `float` (64-bit), `bool`, `[int]`, `[float]`, `[bool]`
- Statements: `let`, assignment and `+= -= *= /= %=`, `if / else if / else`,
  `while`, `for x in lo..hi`, `break`, `continue`, `return`
- Operators: `+ - * / %`, `& | ^ << >>`, comparisons, `&& || !`
- Built-ins: `print`, `len`, `sqrt`, `int`, `float`, `new T[n]`
- No implicit conversions. At most 6 int-like and 6 float parameters.

## Pipeline

| File | Stage |
|---|---|
| `front.py` | lexer, recursive-descent parser |
| `lower.py` | type checking, three-address IR, short-circuit and rotated loops |
| `optimize.py` | inlining, constant/copy propagation, folding, strength reduction, dead code |
| `regalloc.py` | liveness-based graph-colouring register allocation |
| `codegen.py` | x86-64 emission and calling conventions |
| `runtime.c` | printing, allocation and error handling |

## Limits

No strings, structs, modules or input. Arrays are never freed. Integer division
by zero crashes with a hardware fault. No loop-invariant code motion,
bounds-check elimination or vectorisation yet; these are the next speed wins.
