"""Small, exact arithmetic for standalone calculations in support chat."""
import ast
from fractions import Fraction
import operator
import re

from app.services.support_knowledge import normalize


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_FUNCTIONS = {'min': min, 'max': max}
_RECORDS = re.compile(r'\b(?:mssv|sinh vien|hoc sinh|lop|diem|bai thi|ky thi|ket qua thi|ket qua cua|tra cuu|proctoowl|tai khoan)\b')


def is_calculation(query):
    text = normalize(query)
    if _RECORDS.search(text):
        return False
    # A numeric question about a fee or total need not mention "math".
    return bool(re.search(r'\b(?:phep tinh|bieu thuc|tinh tong|tinh rieng)\b|\b(?:min|max)\s*\(', text)
                or (len(re.findall(r'\d+', text)) >= 2
                    and re.search(r'\b(?:tong (?:tien|phi|chi phi)|tinh (?:phi|tien)|bao nhieu (?:tien|dong))\b', text)))


def _value(node, steps):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return Fraction(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = _value(node.operand, steps)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left, right = _value(node.left, steps), _value(node.right, steps)
        return _OPERATORS[type(node.op)](left, right)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCTIONS and len(node.args) >= 2 and not node.keywords):
        values = [_value(arg, steps) for arg in node.args]
        answer = _FUNCTIONS[node.func.id](values)
        steps.append(f"{node.func.id}({', '.join(map(str, values))}) = {answer}")
        return answer
    raise ValueError('unsupported expression')


def calculate(query):
    """Parse a complete expression only. No execution, attribute access, names or floats."""
    text = normalize(query).strip()
    if len(text) > 600 or _RECORDS.search(text):
        return None
    # Only accept an entire calculation with optional presentation instructions.
    # Never evaluate a numeric fragment extracted from a larger word problem.
    body = re.sub(r'^(?:(?:hay|vui long|giup toi) )?(?:tinh|kiem tra lai)\b\s*', '', text)
    body = re.sub(r'^(?:rieng tung so hang (?:trong|cua) )?(?:gia tri (?:cua )?)?'
                  r'(?:(?:bieu thuc|phep tinh)\b)?\s*[:=]?\s*', '', body)
    # Accept only formatting instructions, never arbitrary prose after the expression.
    suffix = re.search(
        r'(?:[.,?!]\s*|\s+)(?P<format>chi (?:viet|tra ve|ghi|hien thi|can) '
        r'(?:(?:mot |con )?so|(?:dap an|ket qua)(?: bang so)?)'
        r'|va giai thich(?: bang cach tinh rieng tung ham (?:min|max))?'
        r'|roi cong lai(?:[.,]?\s+(?:viet|trinh bay)(?: ngan gon)? trong \d+ dong)?)'
        r'[.!?]?$', body)
    expr = body[:suffix.start()] if suffix else body
    expr = expr.strip().rstrip('?!').strip().translate(str.maketrans('×÷−', '*/-'))
    # A single dot is ambiguous in free text. Only combine unambiguous
    # Vietnamese thousands groups when there are multiple separators.
    expr = re.sub(r'(?<![\d.])\d{1,3}(?:\.\d{3}){2,}(?![\d.])',
                  lambda m: m[0].replace('.', ''), expr)
    expr = expr.removesuffix('.').strip()
    if not re.fullmatch(r'(?:min|max|[0-9()+*/,\s-])+', expr):
        return None
    if len(expr) > 256 or not re.search(r'[-+*/]|min|max', expr):
        return None
    try:
        root = ast.parse(expr, mode='eval').body
        if not isinstance(root, (ast.Call, ast.BinOp)) or sum(1 for _ in ast.walk(root)) > 80:
            return None
        steps = []
        result = _value(root, steps)
    except (SyntaxError, ValueError, RecursionError, ZeroDivisionError):
        return None
    if suffix and suffix['format'].startswith('chi '):
        return str(result)
    if not steps:
        return f'{expr} = {result}'
    return '\n'.join([*steps, f'Kết quả = {result}'])
