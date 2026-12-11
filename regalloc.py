"""Chaitin-Briggs graph-colouring register allocator."""
from collections import defaultdict
from lower import V
from optimize import liveness

CALLER = ["rsi", "rdi", "r8", "r9", "r10", "r11"]
CALLEE = ["rbx", "rbp", "r12", "r13", "r14", "r15"]
XMM = [f"xmm{n}" for n in range(2, 16)]          # all caller-saved on System V
PALETTE = {"g": CALLER + CALLEE, "f": XMM}       # rax rcx rdx xmm0 xmm1: scratch
CLOBBERS = set(CALLER) | set(XMM)
CALLS = {"call", "print", "alloc"}

def allocate(f):
    """Return ({vreg: register or stack operand}, number of spill slots)."""
    after, entry = liveness(f)
    graph, weight = defaultdict(set), defaultdict(float)
    banned, friends = defaultdict(set), defaultdict(set)

    def edge(a, b):
        if a is not b and a.cls == b.cls:
            graph[a].add(b)
            graph[b].add(a)

    for p in f.params:                    # parameters are all defined at once
        graph[p]
        for other in list(entry) + f.params:
            edge(p, other)

    for n, i in enumerate(f.code):
        for v in [a for a in i.args if isinstance(a, V)] + ([i.dst] if i.dst else []):
            graph[v]
            weight[v] += 10.0 ** min(i.depth, 6)
        copy = i.args[0] if i.op == "mov" and isinstance(i.args[0], V) else None
        if i.dst is not None:
            for other in after[n]:
                if other is not copy:
                    edge(i.dst, other)
            if copy:
                friends[i.dst].add(copy)
                friends[copy].add(i.dst)
        if i.op in CALLS:
            for v in after[n]:
                if v is not i.dst:
                    banned[v] |= CLOBBERS

    # Simplify: peel off nodes that are guaranteed a colour.
    free = {v: len([c for c in PALETTE[v.cls] if c not in banned[v]]) for v in graph}
    degree = {v: len(graph[v]) for v in graph}
    todo = sorted(graph, key=lambda v: v.id)
    remaining, stack = set(todo), []
    while remaining:
        easy = [v for v in todo if v in remaining and degree[v] < free[v]]
        if not easy:                      # optimistic spill candidate: cheapest first
            easy = [min((v for v in todo if v in remaining),
                        key=lambda v: weight[v] / (degree[v] + 1))]
        for v in easy:
            remaining.discard(v)
            stack.append(v)
            for n in graph[v]:
                degree[n] -= 1

    where, slots = {}, 0
    for v in reversed(stack):
        taken = {where.get(n) for n in graph[v]} | banned[v]
        options = [c for c in PALETTE[v.cls] if c not in taken]
        if options:
            preferred = [where[x] for x in friends[v] if where.get(x) in options]
            where[v] = preferred[0] if preferred else options[0]
        else:
            where[v] = f"qword ptr [rsp+{8 * slots}]"
            slots += 1
    return where, slots
