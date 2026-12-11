#!/usr/bin/env python3
"""Differential fuzzer: random Bolt programs vs. a Python model of the semantics."""
import os, random, subprocess, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from boltc import compile_source, build, HOST

def wrap(x):
    x &= (1 << 64) - 1
    return x - (1 << 64) if x >> 63 else x

def tdiv(a, b):
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q

def tmod(a, b):
    return a - b * tdiv(a, b)

def gen_expr(r, names, depth):
    """Return (bolt_source, python_source) for an int expression."""
    if depth == 0 or r.random() < 0.25:
        if r.random() < 0.7:
            n = r.choice(names)
            return n, n
        c = r.choice([0, 1, 2, 3, 7, 8, 16, 1000, 2**31, 10**12])
        return str(c), str(c)
    a, pa = gen_expr(r, names, depth - 1)
    b, pb = gen_expr(r, names, depth - 1)
    op = r.choice(["+", "-", "*", "&", "|", "^", "/", "%", "<<", ">>", "<"])
    if op in "/%":
        c = r.choice([2, 3, 4, 7, 16, 1024])
        fn = "tdiv" if op == "/" else "tmod"
        return f"({a} {op} {c})", f"{fn}({pa}, {c})"
    if op in ("<<", ">>"):
        if r.random() < 0.5:
            c = r.randrange(8)
            return f"({a} {op} {c})", f"wrap({pa} {op} {c})"
        return f"({a} {op} ({b} & 7))", f"wrap({pa} {op} ({pb} & 7))"
    if op == "<":
        return f"int({a} < {b})", f"int({pa} < {pb})"
    return f"({a} {op} {b})", f"wrap({pa} {op} {pb})"

def gen_program(seed):
    r = random.Random(seed)
    names = [f"v{i}" for i in range(r.randint(3, 24))]
    params = [f"p{i}" for i in range(6)]
    big_a, big_p = gen_expr(r, params, 3)
    bolt = [f"fn mix({', '.join(p + ': int' for p in params)}) -> int {{ return {big_a}; }}",
            # recursive, so never inlined: exercises the calling convention
            "fn rec(a: int, x: float, b: int, y: float, n: int) -> float {",
            "  if n == 0 { return x - y + float(a - b); }",
            "  return rec(b, y, a, x, n - 1) + x; }",
            "fn main() {", "  let arr = new int[16];", "  let f = 0.5;"]
    py = ["def mix(p0,p1,p2,p3,p4,p5): return " + big_p,
          "def rec(a,x,b,y,n): return x-y+float(wrap(a-b)) if n==0 else rec(b,y,a,x,n-1)+x",
          "arr = [0]*16", "f = 0.5"]
    for n in names:
        v = r.randrange(-50, 50)
        bolt.append(f"  let {n} = {v};" if v >= 0 else f"  let {n} = -{-v};")
        py.append(f"{n} = {v}")
    bolt.append("  for k in 0..5 {")
    py.append("for k in range(5):")
    scope = names + ["k"]
    for _ in range(r.randint(5, 30)):
        t, roll = r.choice(names), r.random()
        e, pe = gen_expr(r, scope, 3)
        if roll < 0.45:
            bolt.append(f"    {t} = {e};"); py.append(f"    {t} = {pe}")
        elif roll < 0.6:
            args = [r.choice(scope) for _ in range(6)]
            bolt.append(f"    {t} = mix({', '.join(args)});")
            py.append(f"    {t} = mix({', '.join(args)})")
        elif roll < 0.7:
            bolt.append(f"    arr[{e} & 15] += {t};")
            py.append(f"    _i = {pe} & 15\n    arr[_i] = wrap(arr[_i] + {t})")
        elif roll < 0.8:
            u, w = r.choice(scope), r.choice(scope)
            op = r.choice(["<", "<=", "==", "!=", ">", ">="])
            j, pj = r.choice([("&&", "and"), ("||", "or")])
            bolt.append(f"    if {u} {op} {w} {j} !({t} > 3) {{ {t} = {e}; }} else {{ {t} += 1; }}")
            py.append(f"    if {u} {op} {w} {pj} not ({t} > 3): {t} = {pe}\n"
                      f"    else: {t} = wrap({t} + 1)")
        else:
            u = r.choice(scope)
            bolt.append(f"    f = rec({t}, f, {u}, float({u} & 255), 3) * 0.25;")
            py.append(f"    f = rec({t}, f, {u}, float({u} & 255), 3) * 0.25")
        if r.random() < 0.1:
            bolt.append(f"    print({t});"); py.append(f"    print({t})")
    bolt.append("  }")
    for n in names:
        bolt.append(f"  print({n});"); py.append(f"print({n})")
    bolt += ["  for i in 0..16 { print(arr[i]); }", "  print(f);", "}"]
    py += ["for i in range(16): print(arr[i])", "print('%.10g' % f)"]
    return "\n".join(bolt), "\n".join(py)

def expected(py):
    out = []
    env = {"wrap": wrap, "tdiv": tdiv, "tmod": tmod,
           "print": lambda x: out.append(str(x))}
    exec(py, env)
    return "".join(line + "\n" for line in out)

def main(count, target):
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        for seed in range(count):
            bolt, py = gen_program(seed)
            want = expected(py)
            for opt in (True, False):
                exe = os.path.join(tmp, "t.exe")
                build(compile_source(bolt, opt=opt, target=target), exe, target)
                got = subprocess.run([exe], capture_output=True, text=True).stdout
                if got != want:
                    failures += 1
                    print(f"FAIL seed={seed} opt={opt}")
    print(f"{count} programs x 2 modes, {failures} failures")
    return failures

if __name__ == "__main__":
    sys.exit(bool(main(int(sys.argv[1]) if len(sys.argv) > 1 else 200,
                       sys.argv[2] if len(sys.argv) > 2 else HOST)))
