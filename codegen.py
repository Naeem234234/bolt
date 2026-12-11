"""x86-64 code generation for Linux and Windows (GNU assembler, Intel syntax).

Bolt functions call each other with the same private convention on both systems.
Only calls into the C runtime (runtime.c) follow the platform ABI."""
import struct, sys
from lower import V, F
from regalloc import allocate, CALLEE

ARG_REGS = {"g": ["rsi", "rdi", "r8", "r9", "r10", "r11"],
            "f": ["xmm2", "xmm3", "xmm4", "xmm5", "xmm6", "xmm7"]}
CC = {"eq": "e", "ne": "ne", "lt": "l", "le": "le", "gt": "g", "ge": "ge"}
INVERSE = {"eq": "ne", "ne": "eq", "lt": "ge", "ge": "lt", "gt": "le", "le": "gt"}
SIMPLE = {"add": "add", "sub": "sub", "mul": "imul", "and": "and",
          "or": "or", "xor": "xor",
          "fadd": "addsd", "fsub": "subsd", "fmul": "mulsd", "fdiv": "divsd"}
COMMUTES = {"add", "mul", "and", "or", "xor", "fadd", "fmul"}

def is_mem(s):
    return s.startswith("qword")

def is_imm(s):
    return s[0] in "-0123456789"

def is_xmm(s):
    return s.startswith("xmm")

def is_reg(s):
    return not is_mem(s) and not is_imm(s)

class Codegen:
    def __init__(self, target):
        self.windows = target == "windows"
        self.int_arg = "rcx" if self.windows else "rdi"
        self.out, self.floats, self.skips = [], {}, 0

    def asm(self, line):
        self.out.append("    " + line)

    def label(self, name):
        self.out.append(name + ":")

    def skip(self):
        self.skips += 1
        return f".LS{self.skips}"

    def loc(self, a):
        if isinstance(a, V):
            return self.where[a]
        if isinstance(a, F):
            bits = struct.unpack("<Q", struct.pack("<d", a))[0]
            name = self.floats.setdefault(bits, f".LC{len(self.floats)}")
            return f"qword ptr [rip+{name}]"
        return str(a)

    def mov(self, d, s):
        if d == s:
            return
        if is_xmm(d) or is_xmm(s):
            self.asm(f"{'movapd' if is_xmm(d) and is_xmm(s) else 'movsd'} {d}, {s}")
        elif is_mem(d) and (is_mem(s) or (is_imm(s) and not -2**31 <= int(s) < 2**31)):
            self.asm(f"mov rax, {s}")
            self.asm(f"mov {d}, rax")
        else:
            self.asm(f"mov {d}, {s}")

    def into(self, s, scratch):
        """Return a register holding s, loading it into scratch if necessary."""
        if is_reg(s):
            return s
        self.mov(scratch, s)
        return scratch

    def parallel_move(self, moves):
        pending = [(d, s) for d, s in moves if d != s]
        while pending:
            for n, (d, s) in enumerate(pending):
                if all(d != other for _, other in pending):
                    self.mov(d, s)
                    del pending[n]
                    break
            else:                                   # a cycle: break it
                d = pending[0][0]
                scratch = "xmm0" if is_xmm(d) else "rax"
                self.mov(scratch, d)
                pending = [(x, scratch if y == d else y) for x, y in pending]

    def runtime_call(self, name):
        if self.windows:                      # Win64 requires 32 bytes of shadow space
            self.asm("sub rsp, 32")
        self.asm(f"call {name}")
        if self.windows:
            self.asm("add rsp, 32")

    def arg_registers(self, values):
        used = {"g": 0, "f": 0}
        result = []
        for v in values:
            cls = v.cls if isinstance(v, V) else ("f" if isinstance(v, F) else "g")
            result.append(ARG_REGS[cls][used[cls]])
            used[cls] += 1
        return result

    # ------------------------------------------------------------ functions
    def function(self, f):
        self.where, slots = allocate(f)
        saved = [r for r in CALLEE if r in self.where.values()]
        frame = 8 * slots
        if (8 + 8 * len(saved) + frame) % 16:
            frame += 8
        self.exit = f".Lexit_{f.name}"
        self.asm(".p2align 4")
        self.label("bl_" + f.name)
        for r in saved:
            self.asm(f"push {r}")
        if self.windows:                      # grow the stack one guard page at a time
            for offset in range(4096, frame + 1, 4096):
                self.asm(f"test byte ptr [rsp-{offset}], al")
        if frame:
            self.asm(f"sub rsp, {frame}")
        self.parallel_move([(self.loc(p), r) for p, r in
                            zip(f.params, self.arg_registers(f.params))])
        seen, loops = set(), set()
        for i in f.code:                      # backward branch targets = loops
            if i.op == "label":
                seen.add(i.x)
            elif i.op == "br" and i.x[2] in seen:
                loops.add(i.x[2])
        for n, i in enumerate(f.code):
            if i.op == "jmp":                 # drop jumps to the next instruction
                rest = n + 1
                while rest < len(f.code) and f.code[rest].op == "label":
                    if f.code[rest].x == i.x:
                        break
                    rest += 1
                if rest < len(f.code) and f.code[rest].op == "label":
                    continue
            if i.op == "label" and i.x in loops:
                self.asm(".p2align 4")
            self.instruction(i)
        self.label(self.exit)
        if frame:
            self.asm(f"add rsp, {frame}")
        for r in reversed(saved):
            self.asm(f"pop {r}")
        self.asm("ret")

    # --------------------------------------------------------- instructions
    def compare(self, a, b, cc, isfloat):
        """Set flags for `a cc b`; return the condition-code suffix to test."""
        x, y = self.loc(a), self.loc(b)
        if isfloat:
            if cc in ("lt", "le"):            # only 'above' tests are NaN-safe
                x, y = y, x
                cc = {"lt": "gt", "le": "ge"}[cc]
            self.asm(f"ucomisd {self.into(x, 'xmm0')}, {y}")
            return {"gt": "a", "ge": "ae", "eq": "e", "ne": "ne"}[cc]
        if is_imm(x) or (is_mem(x) and is_mem(y)):
            x = self.into(x, "rax")
        self.asm(f"cmp {x}, {y}")
        return CC[cc]

    def instruction(self, i):
        op = i.op
        d = self.loc(i.dst) if i.dst is not None else None
        s = [self.loc(a) for a in i.args]
        if op == "label":
            self.label(i.x)
        elif op == "jmp":
            self.asm(f"jmp {i.x}")
        elif op == "mov":
            self.mov(d, s[0])
        elif op == "add" and is_reg(d) and is_reg(s[0]) and not is_mem(s[1]) \
                and d not in s:
            self.asm(f"lea {d}, [{s[0]}+{s[1]}]")
        elif op == "sub" and is_reg(d) and is_reg(s[0]) and is_imm(s[1]) \
                and d != s[0] and int(s[1]) > -2**31:
            self.asm(f"lea {d}, [{s[0]}-({s[1]})]")
        elif op in SIMPLE:
            a, b = s
            scratch = "xmm0" if op[0] == "f" else "rax"
            if is_reg(d) and op in COMMUTES and d == b and d != a:
                a, b = b, a
            t = d if is_reg(d) and (d != b or a == b) else scratch
            self.mov(t, a)
            self.asm(f"{SIMPLE[op]} {t}, {t if a == b == d else b}")
            self.mov(d, t)
        elif op in ("shl", "sar"):
            if is_imm(s[1]):
                t = d if is_reg(d) else "rax"
                self.mov(t, s[0])
                self.asm(f"{op} {t}, {int(s[1]) & 63}")
            else:
                t = "rax"
                self.mov("rax", s[0])
                self.mov("rcx", s[1])
                self.asm(f"{op} rax, cl")
            self.mov(d, t)
        elif op in ("div", "mod"):
            self.mov("rax", s[0])
            divisor = self.into(s[1], "rcx") if is_imm(s[1]) else s[1]
            self.asm("cqo")
            self.asm(f"idiv {divisor}")
            self.mov(d, "rax" if op == "div" else "rdx")
        elif op in ("divpow", "modpow"):          # signed division by 2**k
            k = int(s[1])
            self.mov("rax", s[0])
            self.asm("mov rdx, rax")
            self.asm("sar rdx, 63")
            self.asm(f"shr rdx, {64 - k}")        # bias negative dividends
            self.asm("add rax, rdx")
            if op == "divpow":
                self.asm(f"sar rax, {k}")
            else:
                self.asm(f"and rax, {(1 << k) - 1}")
                self.asm("sub rax, rdx")
            self.mov(d, "rax")
        elif op == "cmp":
            cc, isfloat = i.x
            suffix = self.compare(i.args[0], i.args[1], cc, isfloat)
            self.asm(f"set{suffix} al")
            if isfloat and cc in ("eq", "ne"):
                self.asm(f"set{'np' if cc == 'eq' else 'p'} dl")
                self.asm(f"{'and' if cc == 'eq' else 'or'} al, dl")
            self.asm("movzx eax, al")
            self.mov(d, "rax")
        elif op == "br":
            cc, negate, target, isfloat = i.x
            a, b = i.args
            if not isfloat:
                suffix = self.compare(a, b, INVERSE[cc] if negate else cc, False)
                self.asm(f"j{suffix} {target}")
            elif cc in ("eq", "ne"):
                self.compare(a, b, "eq", True)
                if (cc == "eq") != negate:        # jump when equal and ordered
                    over = self.skip()
                    self.asm(f"jp {over}")
                    self.asm(f"je {target}")
                    self.label(over)
                else:
                    self.asm(f"jne {target}")
                    self.asm(f"jp {target}")
            else:
                suffix = self.compare(a, b, cc, True)
                if negate:                        # unordered counts as false
                    suffix = {"a": "be", "ae": "b"}[suffix]
                self.asm(f"j{suffix} {target}")
        elif op == "i2f":
            t = d if is_reg(d) else "xmm0"
            src = self.into(s[0], "rax") if is_imm(s[0]) else s[0]
            self.asm(f"pxor {t}, {t}")
            self.asm(f"cvtsi2sd {t}, {src}")
            self.mov(d, t)
        elif op == "f2i":
            t = d if is_reg(d) else "rax"
            self.asm(f"cvttsd2si {t}, {s[0]}")
            self.mov(d, t)
        elif op == "sqrt":
            t = d if is_reg(d) else "xmm0"
            self.asm(f"sqrtsd {t}, {s[0]}")
            self.mov(d, t)
        elif op == "len":
            base = self.into(s[0], "rcx")
            t = d if is_reg(d) else "rax"
            self.asm(f"mov {t}, qword ptr [{base}-8]")
            self.mov(d, t)
        elif op == "bounds":
            base = self.into(s[0], "rcx")
            index = self.into(s[1], "rdx") if is_imm(s[1]) else s[1]
            self.asm(f"cmp {index}, qword ptr [{base}-8]" if is_reg(index) else
                     f"mov rdx, {index}\n    cmp rdx, qword ptr [{base}-8]")
            self.asm("jae bolt_oob")              # unsigned: catches negatives too
        elif op in ("load", "store"):
            base = self.into(s[0], "rcx")
            index = s[1] if is_imm(s[1]) else self.into(s[1], "rdx")
            address = f"qword ptr [{base}+{index}*8]" if not is_imm(index) \
                else f"qword ptr [{base}+({index})*8]"
            if op == "load":
                t = d if is_reg(d) else "rax"
                self.mov(t, address)
                self.mov(d, t)
            else:
                value = self.into(s[2], "rax") if is_mem(s[2]) else s[2]
                self.mov(address, value) if not is_xmm(value) else \
                    self.asm(f"movsd {address}, {value}")
        elif op == "alloc":
            self.mov(self.int_arg, s[0])
            self.runtime_call("bolt_alloc")
            self.mov(d, "rax")
        elif op == "print":
            self.mov("xmm0" if i.x == "float" else self.int_arg, s[0])
            self.runtime_call(f"bolt_print_{i.x}")
        elif op == "call":
            self.parallel_move(list(zip(self.arg_registers(i.args), s)))
            self.asm(f"call bl_{i.x}")
            if d is not None:
                self.mov(d, "xmm0" if i.dst.cls == "f" else "rax")
        elif op == "ret":
            if s:
                isf = isinstance(i.args[0], F) or getattr(i.args[0], "cls", "") == "f"
                self.mov("xmm0" if isf else "rax", s[0])
            self.asm(f"jmp {self.exit}")
        else:
            raise AssertionError(op)

def entry(windows):
    """bolt_entry is called by C, so it must keep what C expects to be preserved."""
    lines = [".globl bolt_entry", "bolt_entry:"]
    if windows:          # rsi, rdi and xmm6-xmm15 are callee-saved on Windows only
        lines += ["    push rsi", "    push rdi", "    sub rsp, 168"]
        lines += [f"    movaps [rsp+{16 * n}], xmm{n + 6}" for n in range(10)]
        lines += ["    call bl_main"]
        lines += [f"    movaps xmm{n + 6}, [rsp+{16 * n}]" for n in range(10)]
        lines += ["    add rsp, 168", "    pop rdi", "    pop rsi", "    ret"]
    else:
        lines += ["    sub rsp, 8", "    call bl_main", "    add rsp, 8", "    ret"]
    lines += ["bolt_oob:", "    and rsp, -16", "    sub rsp, 32", "    call bolt_die_oob"]
    return lines

def generate(funcs, target):
    gen = Codegen(target)
    for f in funcs:
        gen.function(f)
    pe = sys.platform == "win32"          # object format of the machine assembling
    data = [".section .rdata,\"dr\"" if pe else ".section .rodata", ".p2align 3"]
    data += [f"{name}: .quad {bits}" for bits, name in gen.floats.items()]
    if not pe:
        data.append('.section .note.GNU-stack,"",@progbits')
    return "\n".join([".intel_syntax noprefix", ".text"] + gen.out
                     + entry(gen.windows) + data) + "\n"
