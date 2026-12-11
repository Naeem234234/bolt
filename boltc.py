#!/usr/bin/env python3
"""boltc: compile a .bolt file to a native x86-64 Linux or Windows executable."""
import argparse, os, subprocess, sys, tempfile

from front import Parser, CompileError
from lower import lower
from optimize import optimize, legalize
from codegen import generate

HOST = "windows" if sys.platform == "win32" else "linux"
RUNTIME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runtime.c")

def build(asm, out, target=HOST):
    """Assemble the generated code and link it with the C runtime."""
    flags = ["-O2"]
    if HOST == "windows":      # C99 printf formats; same 8 MB stack as Linux
        flags += ["-D__USE_MINGW_ANSI_STDIO=1", "-Wl,--stack,8388608"]
    elif target == "windows":  # test mode: Windows calling convention on Linux
        flags += ["-DBOLT_MS_ABI"]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "out.s")
        with open(path, "w") as fh:
            fh.write(asm)
        subprocess.run(["gcc", path, RUNTIME, "-o", out] + flags, check=True)

def compile_source(source, checked=True, opt=True, target=HOST):
    funcs = lower(Parser(source).program(), checked)
    if opt:
        optimize(funcs)
    legalize(funcs)
    return generate(funcs, target)

def main():
    ap = argparse.ArgumentParser(prog="boltc")
    ap.add_argument("source")
    ap.add_argument("-o", "--output")
    ap.add_argument("-S", "--asm", action="store_true", help="write assembly only")
    ap.add_argument("--run", action="store_true", help="run after compiling")
    ap.add_argument("--unchecked", action="store_true", help="no array bounds checks")
    ap.add_argument("--no-opt", action="store_true", help="skip IR optimisations")
    ap.add_argument("--target", choices=["linux", "windows"], default=HOST,
                    help="calling convention (default: this machine's)")
    args = ap.parse_args()
    out = args.output or os.path.splitext(args.source)[0] + (".s" if args.asm else "")
    if HOST == "windows" and not args.asm and not out.lower().endswith(".exe"):
        out += ".exe"
    try:
        with open(args.source) as fh:
            asm = compile_source(fh.read(), not args.unchecked, not args.no_opt, args.target)
    except (CompileError, OSError) as e:
        sys.exit(f"boltc: {args.source}: {e}")
    if args.asm:
        with open(out, "w") as fh:
            fh.write(asm)
        return
    build(asm, out, args.target)
    if args.run:
        sys.exit(subprocess.run([os.path.abspath(out)]).returncode)

if __name__ == "__main__":
    main()
