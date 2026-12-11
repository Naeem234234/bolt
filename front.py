"""Bolt front end: lexer and parser. AST nodes are tuples: (kind, line, ...)."""
import re

class CompileError(Exception):
    pass

TOKEN = re.compile(r"""
    (?P<ws>\s+|//[^\n]*)
  | (?P<float>\d+\.\d+(?:[eE][+-]?\d+)?)
  | (?P<int>\d+)
  | (?P<id>[A-Za-z_]\w*)
  | (?P<op>->|\.\.|<<|>>|<=|>=|==|!=|&&|\|\||\+=|-=|\*=|/=|%=|[-+*/%<>=!&|^(){}\[\],:;])
""", re.X)
KEYWORDS = {"fn", "let", "if", "else", "while", "for", "in", "return",
            "break", "continue", "true", "false", "new"}
PRECEDENCE = [["||"], ["&&"], ["==", "!="], ["<", "<=", ">", ">="], ["|"],
              ["^"], ["&"], ["<<", ">>"], ["+", "-"], ["*", "/", "%"]]

def lex(src):
    pos, line, out = 0, 1, []
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m:
            raise CompileError(f"line {line}: unexpected character {src[pos]!r}")
        kind, text = m.lastgroup, m.group()
        if kind != "ws":
            if kind == "op" or (kind == "id" and text in KEYWORDS):
                kind = text
            out.append((kind, text, line))
        line += text.count("\n")
        pos = m.end()
    out.append(("eof", "<eof>", line))
    return out

class Parser:
    def __init__(self, src):
        self.toks, self.i = lex(src), 0

    def peek(self):
        return self.toks[self.i][0]

    def line(self):
        return self.toks[self.i][2]

    def eat(self, kind=None):
        tok = self.toks[self.i]
        if kind and tok[0] != kind:
            raise CompileError(f"line {tok[2]}: expected '{kind}', found '{tok[1]}'")
        self.i += 1
        return tok[1]

    def accept(self, kind):
        if self.peek() == kind:
            self.i += 1
            return True
        return False

    def program(self):
        funcs = []
        while self.peek() != "eof":
            funcs.append(self.function())
        return funcs

    def type(self):
        if self.accept("["):
            elem = self.type()
            self.eat("]")
            if elem not in ("int", "float", "bool"):
                raise CompileError(f"line {self.line()}: only flat arrays are supported")
            return "[" + elem + "]"
        line, name = self.line(), self.eat("id")
        if name not in ("int", "float", "bool"):
            raise CompileError(f"line {line}: unknown type '{name}'")
        return name

    def function(self):
        line = self.line()
        self.eat("fn")
        name = self.eat("id")
        self.eat("(")
        params = []
        while not self.accept(")"):
            p = self.eat("id")
            self.eat(":")
            params.append((p, self.type()))
            if self.peek() != ")":
                self.eat(",")
        ret = self.type() if self.accept("->") else "void"
        return (name, line, params, ret, self.block())

    def block(self):
        self.eat("{")
        stmts = []
        while not self.accept("}"):
            stmts.append(self.statement())
        return stmts

    def statement(self):
        line, k = self.line(), self.peek()
        if k == "let":
            self.eat()
            name = self.eat("id")
            typ = self.type() if self.accept(":") else None
            self.eat("=")
            value = self.expr()
            self.eat(";")
            return ("let", line, name, typ, value)
        if k == "if":
            return self.if_stmt()
        if k == "while":
            self.eat()
            cond = self.expr()
            return ("while", line, cond, self.block())
        if k == "for":
            self.eat()
            name = self.eat("id")
            self.eat("in")
            lo = self.expr()
            self.eat("..")
            hi = self.expr()
            return ("for", line, name, lo, hi, self.block())
        if k == "return":
            self.eat()
            value = None if self.peek() == ";" else self.expr()
            self.eat(";")
            return ("return", line, value)
        if k in ("break", "continue"):
            self.eat()
            self.eat(";")
            return (k, line)
        target = self.expr()
        if self.peek() in ("=", "+=", "-=", "*=", "/=", "%="):
            op = self.eat()
            value = self.expr()
            self.eat(";")
            if target[0] not in ("var", "index"):
                raise CompileError(f"line {line}: cannot assign to this expression")
            return ("assign", line, target, op[:-1], value)
        self.eat(";")
        return ("expr", line, target)

    def if_stmt(self):
        line = self.line()
        self.eat("if")
        cond, then, other = self.expr(), self.block(), []
        if self.accept("else"):
            other = [self.if_stmt()] if self.peek() == "if" else self.block()
        return ("if", line, cond, then, other)

    def expr(self, level=0):
        if level == len(PRECEDENCE):
            return self.unary()
        left = self.expr(level + 1)
        while self.peek() in PRECEDENCE[level]:
            line, op = self.line(), self.eat()
            left = ("bin", line, op, left, self.expr(level + 1))
        return left

    def unary(self):
        line = self.line()
        if self.peek() in ("-", "!"):
            op = self.eat()
            return ("un", line, op, self.unary())
        e = self.primary()
        while self.accept("["):
            e = ("index", line, e, self.expr())
            self.eat("]")
        return e

    def primary(self):
        line, k = self.line(), self.peek()
        if k == "int":
            return ("int", line, int(self.eat()))
        if k == "float":
            return ("float", line, float(self.eat()))
        if k in ("true", "false"):
            self.eat()
            return ("bool", line, int(k == "true"))
        if k == "new":                      # new int[n]
            self.eat()
            elem = self.eat("id")
            if elem not in ("int", "float", "bool"):
                raise CompileError(f"line {line}: unknown element type '{elem}'")
            self.eat("[")
            size = self.expr()
            self.eat("]")
            return ("new", line, elem, size)
        if self.accept("("):
            e = self.expr()
            self.eat(")")
            return e
        name = self.eat("id")
        if self.accept("("):
            args = []
            while not self.accept(")"):
                args.append(self.expr())
                if self.peek() != ")":
                    self.eat(",")
            return ("call", line, name, args)
        return ("var", line, name)
