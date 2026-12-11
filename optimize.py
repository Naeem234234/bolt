"""IR optimisations: inlining, constant/copy propagation, strength reduction,
temporary coalescing and dead-code elimination, plus liveness analysis."""
from collections import Counter
from lower import V, F, Ins, Lowerer

MASK = (1 << 64) - 1

def wrap(x):
    x &= MASK
    return x - (1 << 64) if x >> 63 else x

def small(x):
    return -(1 << 31) <= x < (1 << 31)

def is_int(x):
    return type(x) is int

# ---------------------------------------------------------------- inlining
def inline(funcs, limit=60):
    table = {f.name: f for f in funcs}
    for _ in range(3):                      # lets chains of small helpers collapse
        leaves = {f.name for f in funcs
                  if len(f.code) <= limit and all(i.op != "call" for i in f.code)}
        for f in funcs:
            out = []
            for ins in f.code:
                if ins.op == "call" and ins.x in leaves and ins.x != f.name:
                    out.extend(expand(table[ins.x], ins))
                else:
                    out.append(ins)
            f.code = out

def expand(callee, call):
    regs, labels = {}, {}
    end = f".LI{Lowerer.label_count}"
    Lowerer.label_count += 1

    def reg(v):
        if not isinstance(v, V):
            return v
        if v not in regs:
            regs[v] = V(v.cls)
        return regs[v]

    def lab(name):
        return labels.setdefault(name, f"{name}_{end[2:]}")

    out = [Ins("mov", reg(p), [a], None, call.depth)
           for p, a in zip(callee.params, call.args)]
    for i in callee.code:
        depth = i.depth + call.depth
        if i.op == "ret":
            if call.dst is not None:
                out.append(Ins("mov", call.dst, [reg(i.args[0])], None, depth))
            out.append(Ins("jmp", x=end, depth=depth))
            continue
        x = i.x
        if i.op in ("label", "jmp"):
            x = lab(x)
        elif i.op == "br":
            x = (x[0], x[1], lab(x[2]), x[3])
        out.append(Ins(i.op, reg(i.dst), [reg(a) for a in i.args], x, depth))
    out.append(Ins("label", x=end, depth=call.depth))
    return out

# ------------------------------------------------- propagation and folding
FOLD = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b,
        "mul": lambda a, b: a * b, "and": lambda a, b: a & b,
        "or": lambda a, b: a | b, "xor": lambda a, b: a ^ b,
        "shl": lambda a, b: a << (b & 63), "sar": lambda a, b: a >> (b & 63)}

def simplify(i):
    """Fold constants and apply algebraic identities to one instruction."""
    if i.op not in FOLD and i.op not in ("div", "mod"):
        return
    a, b = i.args
    if is_int(a) and is_int(b):
        if i.op in FOLD:
            i.op, i.args = "mov", [wrap(FOLD[i.op](a, b))]
        elif b not in (0, -1):
            q = abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)   # C division
            i.op, i.args = "mov", [wrap(q if i.op == "div" else a - b * q)]
        return
    if i.op in ("add", "mul", "and", "or", "xor") and is_int(a):
        a, b = b, a
        i.args = [a, b]
    if not is_int(b):
        return
    power = b > 1 and b & (b - 1) == 0 and small(b)
    if (b == 0 and i.op in ("add", "sub", "or", "xor", "shl", "sar")) or \
       (b == 1 and i.op in ("mul", "div")):
        i.op, i.args = "mov", [a]
    elif b == 0 and i.op in ("mul", "and"):
        i.op, i.args = "mov", [0]
    elif power and i.op == "mul":
        i.op, i.args = "shl", [a, b.bit_length() - 1]
    elif power and i.op in ("div", "mod"):
        i.op, i.args = i.op + "pow", [a, b.bit_length() - 1]

def propagate(f):
    # A register with exactly one definition, of a constant, is that constant.
    defs = Counter(i.dst for i in f.code if i.dst is not None)
    defs.update(f.params)
    consts = {i.dst: i.args[0] for i in f.code
              if i.op == "mov" and defs[i.dst] == 1 and not isinstance(i.args[0], V)
              and (isinstance(i.args[0], F) or small(i.args[0]))}
    known = {}                                  # facts valid inside one block
    for i in f.code:
        if i.op == "label":
            known = {}
            continue
        i.args = [consts.get(a, known.get(a, a)) if isinstance(a, V) else a
                  for a in i.args]
        simplify(i)
        if i.dst is not None:
            d = i.dst
            known.pop(d, None)
            for k in [k for k, v in known.items() if v is d]:
                del known[k]
            if i.op == "mov":
                s = i.args[0]
                if s is not d and (isinstance(s, (V, F)) or small(s)):
                    known[d] = s

def coalesce(f):
    """Rewrite `t = a op b; x = t` into `x = a op b` when t has no other use."""
    uses = Counter(a for i in f.code for a in i.args if isinstance(a, V))
    defs = Counter(i.dst for i in f.code if i.dst is not None)
    out = []
    for i in f.code:
        if (i.op == "mov" and out and isinstance(i.args[0], V)
                and out[-1].dst is i.args[0]
                and uses[i.args[0]] == 1 and defs[i.args[0]] == 1):
            out[-1].dst = i.dst
        else:
            out.append(i)
    f.code = out

# ---------------------------------------------------------------- liveness
def liveness(f):
    """Return the set of registers live after each instruction, and at entry."""
    code = f.code
    starts = {0}
    for n, i in enumerate(code):
        if i.op == "label":
            starts.add(n)
        elif i.op in ("jmp", "br", "ret"):
            starts.add(n + 1)
    starts = sorted(s for s in starts if s < len(code))
    blocks = list(zip(starts, starts[1:] + [len(code)]))
    where = {code[s].x: b for b, (s, _) in enumerate(blocks) if code[s].op == "label"}
    succ, gen, kill = [], [], []
    for b, (s, e) in enumerate(blocks):
        last = code[e - 1]
        nxt = [b + 1] if b + 1 < len(blocks) else []
        if last.op == "jmp":
            succ.append([where[last.x]])
        elif last.op == "br":
            succ.append(nxt + [where[last.x[2]]])
        else:
            succ.append([] if last.op == "ret" else nxt)
        g, k = set(), set()
        for i in code[s:e]:
            g.update(a for a in i.args if isinstance(a, V) and a not in k)
            if i.dst is not None:
                k.add(i.dst)
        gen.append(g)
        kill.append(k)
    live_in = [set() for _ in blocks]
    changed = True
    while changed:
        changed = False
        for b in reversed(range(len(blocks))):
            out = set().union(*(live_in[s] for s in succ[b]))
            new = gen[b] | (out - kill[b])
            if new != live_in[b]:
                live_in[b], changed = new, True
    after = [None] * len(code)
    for b, (s, e) in enumerate(blocks):
        live = set().union(*(live_in[x] for x in succ[b]))
        for n in range(e - 1, s - 1, -1):
            after[n] = set(live)
            i = code[n]
            live.discard(i.dst)
            live.update(a for a in i.args if isinstance(a, V))
    return after, (live_in[0] if blocks else set())

PURE = {"mov", "add", "sub", "mul", "and", "or", "xor", "shl", "sar", "divpow",
        "modpow", "fadd", "fsub", "fmul", "fdiv", "cmp", "i2f", "f2i", "sqrt",
        "load", "len"}

def dce(f):
    while True:
        after, _ = liveness(f)
        keep = [i for n, i in enumerate(f.code)
                if not (i.op in PURE and i.dst not in after[n])
                and not (i.op == "mov" and i.args[0] is i.dst)]
        if len(keep) == len(f.code):
            return
        f.code = keep

def optimize(funcs):
    inline(funcs)
    for f in funcs:
        for _ in range(2):
            propagate(f)
            coalesce(f)
            dce(f)

def legalize(funcs):
    """x86 immediates are 32-bit: move wider literals into a register first."""
    for f in funcs:
        out = []
        for i in f.code:
            for n, a in enumerate(i.args):
                if i.op != "mov" and is_int(a) and not small(a):
                    tmp = V("g")
                    out.append(Ins("mov", tmp, [a], None, i.depth))
                    i.args[n] = tmp
            out.append(i)
        f.code = out
