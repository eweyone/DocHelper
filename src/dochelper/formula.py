"""Небольшое подмножество формул XLSX для сравнения без кеша Excel.
Нет eval, обращения к приложениям или внешним книгам. Незнакомое выражение
помечается непроверенным. Результаты не записываются в исходные книги.
"""
import re
from decimal import Decimal


class Unsupported(Exception):
    pass


CELL = re.compile(r"(?:(?:'((?:[^']|'')+)'|([\w.]+))!)?([A-Z]{1,3})(\d+)(?::([A-Z]{1,3})(\d+))?")
TOKEN = re.compile(r"""(?:(?:'(?:[^']|'')+'|[\w.]+)!)?[A-Z]{1,3}\d+(?::[A-Z]{1,3}\d+)?|"""
                   r'"(?:[^"]|"")*"|SUM|COUNT|AND|IF|\d+(?:\.\d+)?|>=|<>|[(),=+/>-]')


def evaluate(formula, sheet, resolve):
    """Разобрать только допустимые выражения. IF вычисляется лениво."""
    tokens = TOKEN.findall(formula)
    if "".join(tokens)!=formula or len(tokens)>8192:
        raise Unsupported
    pos=0

    def take():
        nonlocal pos
        if pos==len(tokens):
            raise Unsupported
        pos+=1
        return tokens[pos-1]

    def peek():
        return tokens[pos] if pos<len(tokens) else ""

    def parse(priority=0):
        op=take()
        if op in ("IF","AND","SUM","COUNT"):
            if take()!="(":
                raise Unsupported
            args=[parse()]
            while peek()==",":
                take()
                args.append(parse())
            if take()!=")":
                raise Unsupported
            node=(op,args)
        elif op=="(":
            node=parse()
            if take()!=")":
                raise Unsupported
        elif op.startswith('"') or op[0].isdigit() or CELL.fullmatch(op):
            node=(op,[])
        else:
            raise Unsupported
        order={"=":1,">=":1,">":1,"<>":1,"+":2,"-":2,"/":3}
        while order.get(peek(),0)>priority:
            symbol=take()
            node=(symbol,[node,parse(order[symbol])])
        return node

    def number(x):
        if x is None:
            return Decimal(0)
        if not isinstance(x,Decimal):
            raise Unsupported
        return x

    def calc(node):
        op,args=node
        if op=="IF":
            if len(args)!=3:
                raise Unsupported
            condition=calc(args[0])
            if not isinstance(condition,bool):
                raise Unsupported
            return calc(args[1 if condition else 2])
        if op.startswith('"'):
            return op[1:-1].replace('""','"')
        if op[0].isdigit():
            return Decimal(op)
        match=CELL.fullmatch(op)
        if match:
            quoted,plain,col,start,end_col,end=match.groups()
            name=quoted.replace("''","'") if quoted else plain or sheet
            if end:
                if col!=end_col or not 0<=int(end)-int(start)<=100:
                    raise Unsupported
                return [resolve(name,col+str(i)) for i in range(int(start),int(end)+1)]
            return resolve(name,col+start)
        values=[calc(arg) for arg in args]
        if op in ("SUM","COUNT"):
            numeric=[v for item in values for v in (item if isinstance(item,list) else [item])
                     if isinstance(v,Decimal)]
            return sum(numeric,Decimal(0)) if op=="SUM" else Decimal(len(numeric))
        if op=="AND" and all(type(v)==bool for v in values):
            return all(values)
        if len(values)!=2:
            raise Unsupported
        a,b=values
        if op=="=" and type(a)==type(b):
            return a==b
        x,y=number(a),number(b)
        if op=="+": return x+y
        if op=="-": return x-y
        if op=="/": return x/y
        if op==">": return x>y
        if op==">=": return x>=y
        if op=="<>": return x!=y
        raise Unsupported

    tree=parse()
    if pos!=len(tokens):
        raise Unsupported
    result=calc(tree)
    if isinstance(result,list):
        raise Unsupported
    return result
