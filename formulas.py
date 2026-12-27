"""A small numeric language. Parse expressions, never compile or execute user code."""
import ast
import math
import operator
import re
from native import MAX_INT, need

VARIABLES = {
    "channel.capacity": "Total capacity · sat",
    "channel.local_balance": "Local balance · sat",
    "channel.remote_balance": "Capacity minus local balance · sat",
    "channel.ratio": "Local share · 0 to 1",
    "channel.spendable": "Spendable · sat",
    "channel.receivable": "Receivable · sat",
    "channel.uptime": "Direct connection samples online over 30 days · %",
    "channel.base": "Current fixed fee · msat",
    "channel.ppm": "Current variable fee · ppm",
    "node.capacity": "Total channel capacity · sat",
    "node.ratio": "Local share across channels with known balances · 0 to 1",
    "peer.channels": "Public channels observed for the peer",
    "peer.capacity": "Public capacity of this peer · sat",
    "peer.centrality": "Graph centrality as reported by Zeus · %",
    "peer.offers": "Competing active public policies into this peer",
    "simple.base": "Simple Fees proposed base under saved settings · msat",
    "simple.ppm": "Simple Fees proposed variable rate under saved settings · ppm",
    "simple.target": "Simple rebalance target · fraction",
    "simple.trigger": "Outside Simple rebalance band · 1 or 0",
    "simple.room": "Simple rebalance transferable room · sat",
    "simple.low": "Lower balance threshold · fraction",
    "simple.high": "Upper balance threshold · fraction",
}
for q in (25,50,75):
    VARIABLES[f"peer.ppm_p{q}"] = f"Competing variable fees P{q} · ppm"
    VARIABLES[f"peer.base_p{q}"] = f"Competing base fees P{q} · msat"
    VARIABLES[f"network.p{q}"] = f"Weighted network P{q} at 100k sat · effective ppm"
    VARIABLES[f"peer.effective_p{q}"] = f"Weighted offers into peer P{q} at 100k sat · effective ppm"
SERIES = {
    "routing.volume": "Settled outgoing forwards · sat",
    "routing.fees": "Earned fees · sat",
    "routing.earned_ppm": "Rate per settled forward · ppm",
    "rebalance.volume": "Returned liquidity · sat",
    "rebalance.fees": "Paid routing fees · sat",
    "rebalance.cost_ppm": "Cost per settled return · ppm",
    "rebalance.success": "Settled 1 or failed 0 per return attempt",
    "history.ppm": "Hourly local variable rate · ppm",
    "history.base": "Hourly local fixed fee · msat",
    "history.market": "Hourly competing median · ppm",
}
DEFAULT = {
    "fees": "base = simple.base\nppm = simple.ppm",
    "rebalance": ("target_ratio = simple.target\ntrigger = simple.trigger\n"
                  "allow_source = channel.ratio > target_ratio\nallow_destination = channel.ratio < target_ratio\n"
                  "priority = abs(channel.ratio - target_ratio)\nmax_amount = simple.room\nmax_fee_ppm = 150")
}
GUIDE = """Write one assignment per line. Use # for comments. Use earlier variables by name.
Operators + - * / and comparisons < <= == != >= >, and, or, not. Use a if condition else b.
Functions abs(x), min(a,b), max(a,b), clamp(value,low,high), round(x).
Series require sum, count, average, weighted_average or percentile. Use e.g. average(rebalance.cost_ppm, 30d)
or percentile(routing.earned_ppm, 7d, 75). Use positive whole days. Only retained data is available. Weighted averages use payment volume.
Missing observations skip the channel except count returns 0. No external calls, loops or strings.
At most 24 assignments, 300 syntax nodes and 3000 characters. Use only finite values."""
OUTPUT = {
    "fees": "Finish with base (msat) and ppm (parts per million). Nonnegative, rounded half up, then independently limited.",
    "rebalance": ("Return trigger, allow_source and allow_destination (0 or 1), target_ratio (0–1), "
                  "priority (higher first), max_amount (sat) and max_fee_ppm. At least one endpoint must trigger.")
}
OPS = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,
       ast.Lt:operator.lt,ast.LtE:operator.le,ast.Gt:operator.gt,ast.GtE:operator.ge,
       ast.Eq:operator.eq,ast.NotEq:operator.ne}
FUNCS = {"abs":(1,abs),"min":(2,min),"max":(2,max),"round":(1,round),
         "clamp":(3,lambda x,a,b:min(b,max(a,x)))}
AGG = {"average","weighted_average","sum","count","percentile"}


def bounded(x):
    need(type(x) in (float,int,bool) and -1e16 <= x <= 1e16, "Invalid or excessive value.")
    return int(x) if type(x) is bool else x


def key(n):
    if isinstance(n,ast.Name):
        return n.id
    if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name):
        return n.value.id+"."+n.attr
    return ""


class Program:
    def __init__(self, source, kind):
        need(type(source) is str and 0<len(source)<=3000 and source.isascii(), "Use 1–3000 ASCII characters.")
        self.lines, self.windows, self.inputs = [], set(), set()
        names=set()
        try:
            tree=ast.parse(re.sub(r"\b([0-9]+)d\b",r"\1",source))
        except (SyntaxError,ValueError,RecursionError,OverflowError):
            raise ValueError("Check formula syntax.") from None
        need(len(tree.body)<=24 and sum(1 for _ in ast.walk(tree))<=300,"Formula too complex.")
        for line in tree.body:
            need(isinstance(line,ast.Assign) and len(line.targets)==1 and isinstance(line.targets[0],ast.Name),
                 "Use single assignments only.")
            name=line.targets[0].id
            need(re.fullmatch("[a-z][a-z0-9_]{0,39}",name) and name not in names|AGG|FUNCS.keys(),
                 "Use a different lowercase name for each assignment.")
            self.check(line.value,names)
            self.lines.append((name,line.value))
            names.add(name)
        required={x.split(" =")[0] for x in DEFAULT[kind].splitlines()}
        need(required<=names,"Missing outputs: "+", ".join(sorted(required-names)))

    def check(self,n,names):
        if isinstance(n,ast.Constant):
            bounded(n.value)
        elif isinstance(n,(ast.Name,ast.Attribute)):
            need(key(n) in names or key(n) in VARIABLES,"Unknown variable: "+key(n))
            if key(n) in VARIABLES:
                self.inputs.add(key(n))
        elif isinstance(n,ast.Call):
            f=key(n.func)
            need(not n.keywords and f in AGG|FUNCS.keys(),"Unsupported function.")
            if f in AGG:
                need(len(n.args)==(3 if f=="percentile" else 2) and key(n.args[0]) in SERIES,
                     "Use a series and a window in days.")
                d=n.args[1]
                need(isinstance(d,ast.Constant) and type(d.value) is int and 1<=d.value<=MAX_INT,"Use a positive whole number of days.")
                self.windows.add((key(n.args[0]),d.value))
                need(len(self.windows)<=10,"Use at most ten series windows.")
                if f=="percentile":
                    self.check(n.args[2],names)
            else:
                need(len(n.args)==FUNCS[f][0],"Check argument count for "+f)
                for arg in n.args:
                    self.check(arg,names)
        elif (isinstance(n,ast.BinOp) and type(n.op) in OPS or
              isinstance(n,ast.Compare) and len(n.ops)==1 and type(n.ops[0]) in OPS or
              isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.USub,ast.UAdd,ast.Not)) or
              isinstance(n,(ast.BoolOp,ast.IfExp))):
            for arg in ast.iter_child_nodes(n):
                if isinstance(arg,ast.expr):
                    self.check(arg,names)
        else:
            raise ValueError("Unsupported expression.")

    def run(self,values,series):
        trace={}
        def calc(n):
            return bounded(visit(n))
        def visit(n):
            if isinstance(n,ast.Constant):
                return n.value
            if isinstance(n,(ast.Name,ast.Attribute)):
                k=key(n)
                if k in trace:
                    return trace[k]
                need(values.get(k) is not None,"Missing "+k)
                return values[k]
            if isinstance(n,ast.IfExp):
                return calc(n.body if calc(n.test) else n.orelse)
            if isinstance(n,ast.BoolOp):
                return (all if isinstance(n.op,ast.And) else any)(calc(x) for x in n.values)
            if isinstance(n,ast.UnaryOp):
                return {ast.Not:operator.not_,ast.USub:operator.neg,ast.UAdd:operator.pos}[type(n.op)](calc(n.operand))
            if isinstance(n,ast.BinOp):
                return OPS[type(n.op)](calc(n.left),calc(n.right))
            if isinstance(n,ast.Compare):
                return OPS[type(n.ops[0])](calc(n.left),calc(n.comparators[0]))
            f=key(n.func)
            if f in FUNCS:
                args=[calc(x) for x in n.args]
                need(f!="clamp" or args[1]<=args[2],"Invalid clamp bounds.")
                return FUNCS[f][1](*args)
            k,d=key(n.args[0]),n.args[1].value
            rows=series.get((k,d),())
            if f=="count":
                return len(rows)
            need(rows,"Missing "+k)
            if f=="weighted_average":
                return sum(x*w for x,w in rows)/sum(w for x,w in rows)
            a=[x for x,w in rows]
            if f=="percentile":
                q=calc(n.args[2])
                need(0<=q<=100,"Invalid percentile.")
                return sorted(a)[max(0,math.ceil(len(a)*q/100)-1)]
            return sum(a) if f=="sum" else sum(a)/len(a)
        for name,expr in self.lines:
            try:
                trace[name]=calc(expr)
            except ArithmeticError:
                raise ValueError("Arithmetic error in "+name) from None
        return trace
