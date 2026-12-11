#!/usr/bin/env python3
"""Benchmark Bolt against gcc. Reports the best of 3 runs in seconds."""
import os, subprocess, sys, tempfile, time
here = os.path.dirname(os.path.abspath(__file__))
boltc = os.path.join(here, "..", "boltc.py")
builds = {
    "bolt": [sys.executable, boltc, "{n}.bolt"],
    "bolt-unchecked": [sys.executable, boltc, "{n}.bolt", "--unchecked"],
    "gcc -O0": ["gcc", "-O0", "{n}.c"],
    "gcc -O2": ["gcc", "-O2", "{n}.c"],
}
print("bench   " + "".join(f"{b:>16}" for b in builds))
with tempfile.TemporaryDirectory() as tmp:
    for name in ["fib", "sieve", "matmul", "mandel"]:
        row, outputs = f"{name:8}", set()
        for cmd in builds.values():
            exe = os.path.join(tmp, "x.exe")
            subprocess.run([c.format(n=os.path.join(here, name)) for c in cmd]
                           + ["-o", exe], check=True)
            times = []
            for _ in range(3):
                start = time.perf_counter()
                outputs.add(subprocess.check_output([exe]))
                times.append(time.perf_counter() - start)
            row += f"{min(times):16.3f}"
        print(row + ("" if len(outputs) == 1 else "  OUTPUT MISMATCH"), flush=True)
