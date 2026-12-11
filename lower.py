"""Type checking and lowering from the AST to a three-address IR."""
from front import CompileError

class V:
    """A virtual register; cls is 'g' (integer/pointer) or 'f' (float)."""
    n = 0
    def __init__(self, cls):
        V.n += 1
        self.id, self.cls = V.n, cls
    def __repr__(self):
        return f"{self.cls}{self.id}"

class F(float):
    """A float constant operand."""

class Ins:
    __slots__ = ("op", "dst", "args", "x", "depth")
    def __init__(self, op, dst=None, args=(), x=None, depth=0):
        self.op, self.dst, self.args, self.x, self.depth = op, dst, list(args), x, depth

class Func:
    def __init__(self, name, params, ret):
        self.name, self.params, self.ret, self.code = name, params, ret, []

def cls_of(t):
    return "f" if t == "float" else "g"

INT_OPS = {"+": "add", "-": "sub", "*": "mul", "/": "div", "%": "mod",
           "&": "and", "|": "or", "^": "xor", "<<": "shl", ">>": "sar"}
FLOAT_OPS = {"+": "fadd", "-": "fsub", "*": "fmul", "/": "fdiv"}
COMPARE = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
BUILTINS = {"print", "len", "sqrt", "int", "float"}

class Lowerer:
    label_count = 0

    def __init__(self, sigs, checked):
        self.sigs, self.checked = sigs, checked

    def label(self):
        Lowerer.label_count += 1
        return f".L{Lowerer.label_count}"

    def emit(self, op, dst=None, args=(), x=None):
        self.f.code.append(Ins(op, dst, args, x, len(self.loops)))

    def place(self, label):
        self.emit("label", x=label)

    def err(self, node, msg):
        raise CompileError(f"line {node[1]}: {msg}")

    def lookup(self, node, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        self.err(node, f"undefined variable '{name}'")

    def function(self, node):
        name, line, params, ret, body = node
        vregs = [V(cls_of(t)) for _, t in params]
        self.f, self.loops = Func(name, vregs, ret), []
        self.scopes = [{p: (v, t) for (p, t), v in zip(params, vregs)}]
        if self.block(body):                      # control can fall off the end
            if ret != "void":
                raise CompileError(f"line {line}: '{name}' can finish without returning")
            self.emit("ret")
        return self.f

    # Returns False when control never reaches the end of the block.
    def block(self, stmts):
        self.scopes.append({})
        live = True
        for s in stmts:
            live = self.statement(s) and live
        self.scopes.pop()
        return live

    def statement(self, s):
        kind = s[0]
        if kind == "let":
            _, _, name, declared, value = s
            src, t = self.value(value)
            if declared and declared != t:
                self.err(s, f"'{name}' declared {declared} but initialised with {t}")
            v = V(cls_of(t))
            self.emit("mov", v, [src])
            self.scopes[-1][name] = (v, t)
        elif kind == "assign":
            self.assign(s)
        elif kind == "expr":
            self.expr(s[2])
        elif kind == "return":
            if s[2] is None:
                if self.f.ret != "void":
                    self.err(s, "missing return value")
                self.emit("ret")
            else:
                src, t = self.value(s[2])
                if t != self.f.ret:
                    self.err(s, f"returning {t} from a function returning {self.f.ret}")
                self.emit("ret", args=[src])
            return False
        elif kind in ("break", "continue"):
            if not self.loops:
                self.err(s, f"'{kind}' outside a loop")
            self.emit("jmp", x=self.loops[-1][kind == "continue"])
            return False
        elif kind == "if":
            _, _, cond, then, other = s
            else_l, end = self.label(), self.label()
            self.branch(cond, else_l, when=False)
            a = self.block(then)
            if other and a:
                self.emit("jmp", x=end)
            self.place(else_l)
            b = self.block(other) if other else True
            self.place(end)
            return a or b
        elif kind == "while":
            _, _, cond, body = s
            top, test, end = self.label(), self.label(), self.label()
            self.emit("jmp", x=test)          # rotated loop: one branch per iteration
            self.loops.append((end, test))
            self.place(top)
            self.block(body)
            self.place(test)
            self.branch(cond, top, when=True)
            self.loops.pop()
            self.place(end)
        elif kind == "for":
            _, _, name, lo, hi, body = s
            a, ta = self.value(lo)
            b, tb = self.value(hi)
            if ta != "int" or tb != "int":
                self.err(s, "range bounds must be int")
            counter, limit, var = V("g"), V("g"), V("g")
            self.emit("mov", counter, [a])
            self.emit("mov", limit, [b])
            top, step, test, end = (self.label() for _ in range(4))
            self.emit("jmp", x=test)
            self.loops.append((end, step))
            self.place(top)
            self.scopes.append({name: (var, "int")})
            self.emit("mov", var, [counter])
            self.block(body)
            self.scopes.pop()
            self.place(step)
            self.emit("add", counter, [counter, 1])
            self.place(test)
            self.emit("br", args=[counter, limit], x=("lt", False, top, False))
            self.loops.pop()
            self.place(end)
        return True

    def element(self, node):
        base, bt = self.value(node[2])
        index, it = self.value(node[3])
        if not bt.startswith("[") or it != "int":
            self.err(node, f"cannot index {bt} with {it}")
        if self.checked:
            self.emit("bounds", args=[base, index])
        return base, index, bt[1:-1]

    def assign(self, s):
        _, line, target, op, value = s
        if target[0] == "var":
            v, t = self.lookup(target, target[2])
            if op:
                value = ("bin", line, op, target, value)
            src, vt = self.value(value)
            if vt != t:
                self.err(s, f"cannot assign {vt} to {t}")
            self.emit("mov", v, [src])
        else:
            base, index, t = self.element(target)
            if op:                                    # a[i] += x evaluates i once
                old = V(cls_of(t))
                self.emit("load", old, [base, index])
                src, vt = self.binary(s, op, (old, t), self.value(value))
            else:
                src, vt = self.value(value)
            if vt != t:
                self.err(s, f"cannot store {vt} in [{t}]")
            self.emit("store", args=[base, index, src])

    def branch(self, e, target, when):
        """Jump to target if boolean expression e equals `when`."""
        if e[0] == "un" and e[2] == "!":
            return self.branch(e[3], target, not when)
        if e[0] == "bin" and e[2] in ("&&", "||"):
            if (e[2] == "||") == when:
                self.branch(e[3], target, when)
                self.branch(e[4], target, when)
            else:
                skip = self.label()
                self.branch(e[3], skip, not when)
                self.branch(e[4], target, when)
                self.place(skip)
            return
        if e[0] == "bin" and e[2] in COMPARE:
            a, ta = self.value(e[3])
            b, tb = self.value(e[4])
            if ta != tb or ta.startswith("["):
                self.err(e, f"cannot compare {ta} with {tb}")
            self.emit("br", args=[a, b], x=(COMPARE[e[2]], not when, target, ta == "float"))
            return
        src, t = self.value(e)
        if t != "bool":
            self.err(e, f"condition must be bool, not {t}")
        self.emit("br", args=[src, 0], x=("ne", not when, target, False))

    def value(self, e):
        result = self.expr(e)
        if result[1] == "void":
            self.err(e, "this expression has no value")
        return result

    def binary(self, node, op, left, right):
        (a, ta), (b, tb) = left, right
        if ta != tb:
            self.err(node, f"type mismatch: {ta} {op} {tb} (convert with int() or float())")
        if op in COMPARE and not ta.startswith("["):
            d = V("g")
            self.emit("cmp", d, [a, b], (COMPARE[op], ta == "float"))
            return d, "bool"
        table = FLOAT_OPS if ta == "float" else INT_OPS
        allowed = ta in ("int", "float") or (ta == "bool" and op in ("&", "|", "^"))
        if op not in table or not allowed:
            self.err(node, f"operator '{op}' is not defined for {ta}")
        d = V(cls_of(ta))
        self.emit(table[op], d, [a, b])
        return d, ta

    def expr(self, e):
        kind = e[0]
        if kind == "int":
            if e[2] >= 1 << 63:
                self.err(e, "integer literal is too large")
            return e[2], "int"
        if kind == "bool":
            return e[2], "bool"
        if kind == "float":
            return F(e[2]), "float"
        if kind == "var":
            return self.lookup(e, e[2])
        if kind == "bin":
            if e[2] in ("&&", "||"):
                d, end = V("g"), self.label()
                self.emit("mov", d, [0])
                self.branch(e, end, when=False)
                self.emit("mov", d, [1])
                self.place(end)
                return d, "bool"
            return self.binary(e, e[2], self.value(e[3]), self.value(e[4]))
        if kind == "un":
            a, t = self.value(e[3])
            if e[2] == "!" and t == "bool":
                d = V("g")
                self.emit("xor", d, [a, 1])
            elif e[2] == "-" and t == "int":
                d = V("g")
                self.emit("sub", d, [0, a])
            elif e[2] == "-" and t == "float":
                d = V("f")
                self.emit("fmul", d, [a, F(-1.0)])
            else:
                self.err(e, f"operator '{e[2]}' is not defined for {t}")
            return d, t
        if kind == "index":
            base, index, t = self.element(e)
            d = V(cls_of(t))
            self.emit("load", d, [base, index])
            return d, t
        if kind == "new":
            n, t = self.value(e[3])
            if t != "int":
                self.err(e, "array size must be int")
            d = V("g")
            self.emit("alloc", d, [n])
            return d, f"[{e[2]}]"
        return self.call(e)

    def call(self, e):
        _, _, name, args = e
        vals = [self.value(a) for a in args]
        types = [t for _, t in vals]
        srcs = [s for s, _ in vals]
        if name in BUILTINS:
            if len(args) != 1:
                self.err(e, f"{name}() takes one argument")
            a, t = srcs[0], types[0]
            if name == "print" and t in ("int", "float", "bool"):
                self.emit("print", args=[a], x=t)
                return None, "void"
            if name == "len" and t.startswith("["):
                d = V("g"); self.emit("len", d, [a]); return d, "int"
            if name == "sqrt" and t == "float":
                d = V("f"); self.emit("sqrt", d, [a]); return d, "float"
            if name == "float" and t == "int":
                d = V("f"); self.emit("i2f", d, [a]); return d, "float"
            if name == "int" and t in ("float", "bool"):
                d = V("g"); self.emit("f2i" if t == "float" else "mov", d, [a]); return d, "int"
            self.err(e, f"{name}() does not accept {t}")
        if name not in self.sigs:
            self.err(e, f"undefined function '{name}'")
        params, ret = self.sigs[name]
        if types != params:
            self.err(e, f"{name}() expects ({', '.join(params)}), got ({', '.join(types)})")
        d = None if ret == "void" else V(cls_of(ret))
        self.emit("call", d, srcs, name)
        return d, ret

def lower(ast, checked=True):
    sigs = {}
    for name, line, params, ret, _ in ast:
        if name in sigs or name in BUILTINS:
            raise CompileError(f"line {line}: '{name}' is already defined")
        types = [t for _, t in params]
        if types.count("float") > 6 or len(types) - types.count("float") > 6:
            raise CompileError(f"line {line}: at most 6 int and 6 float parameters")
        sigs[name] = (types, ret)
    if sigs.get("main") != ([], "void"):
        raise CompileError("a program needs 'fn main()' with no parameters or result")
    return [Lowerer(sigs, checked).function(f) for f in ast]
