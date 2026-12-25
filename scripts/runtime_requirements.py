"""Bounded, non-executing dependency predicates for the S33 Windows wheel set."""

from dataclasses import dataclass
import operator
import re


NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"
NUMBER = r"\d{1,6}(?:\.\d{1,6}){0,3}"
VERSION = re.compile(rf"(~=|==|!=|<=|>=|<|>)\s*({NUMBER})(\.\*)?")
TOKEN = re.compile(r"""\s*(?:(\(|\))|("(?:[^"\\\r\n]*)"|'(?:[^'\\\r\n]*)')|([A-Za-z_][A-Za-z_0-9]*)|(===|==|!=|~=|>=|<=|>|<))""")
COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, "<=": operator.le,
           ">": operator.gt, ">=": operator.ge}
TARGET = {"implementation_name": "cpython", "platform_python_implementation": "CPython",
          "os_name": "nt", "sys_platform": "win32", "platform_system": "Windows", "platform_machine": "AMD64",
          "python_version": "3.12", "platform_release": None, "platform_version": None}
VERSION_MARKERS = {"python_version", "python_full_version", "implementation_version"}


def normalized(key):
    return re.sub(r"[-_.]+", "-", key).lower()


def _numeric(value):
    if not re.fullmatch(NUMBER, value):
        raise ValueError("仅支持有限数字版本")
    return tuple(map(int, value.split(".")))


def _compare_numeric(value, op, other, wild=False):
    a, b = _numeric(value), _numeric(other)
    if wild:
        if op not in ("==", "!="):
            raise ValueError("仅等值、不等值支持版本通配")
        return COMPARE[op]((a + (0,)*len(b))[:len(b)], b)
    if op == "~=":
        if len(b) < 2:
            raise ValueError("兼容版本至少两位")
        return (a + (0,)*len(b))[:len(b)-1] == b[:-1] and _compare_numeric(value, ">=", other)
    length = max(len(a), len(b))
    return COMPARE[op](a+(0,)*(length-len(a)), b+(0,)*(length-len(b)))


def matches(value, spec):
    if not spec.strip():
        return True
    if spec.startswith("(") and spec.endswith(")"):
        spec = spec[1:-1].strip()
    answers = []
    for item in spec.split(","):
        match = VERSION.fullmatch(item.strip())
        if not match:
            raise ValueError(f"不能独立验证版本条件 {item!r}")
        answers.append(_compare_numeric(value, match[1], match[2], bool(match[3])))
    return all(answers)


def _condition(operands, op, environment):
    a, b = operands
    a_quote, b_quote = a[:1] in ("'", '"'), b[:1] in ("'", '"')
    if a_quote == b_quote:
        raise ValueError("条件需要一个标识和一个文字值")
    key = b if a_quote else a
    if key not in environment:
        raise ValueError(f"未知目标条件 {key!r}")
    left = a[1:-1] if a_quote else environment[key]
    right = b[1:-1] if b_quote else environment[key]
    if left is None or right is None:
        return None
    if key == "extra":
        left, right = normalized(left), normalized(right)
    if op in ("in", "not in"):
        return (left in right) == (op == "in")
    if key in VERSION_MARKERS:
        return _compare_numeric(left, op, right)
    if op not in COMPARE:
        raise ValueError(f"不支持此条件操作符 {op!r}")
    return COMPARE[op](left, right)


def _joint(values, *, either):
    # An unknown Windows build number only blocks decisions that depend on it.
    if either:
        return True if True in values else (None if None in values else False)
    return False if False in values else (None if None in values else True)


def marker_is_true(raw, *, python, extra):
    if not raw:
        return True
    parts, pos = [], 0
    while pos < len(raw):
        match = TOKEN.match(raw, pos)
        if match is None or len(parts) >= 192:
            raise ValueError("不能解释平台或可选依赖条件")
        parts.append(next(piece for piece in match.groups() if piece is not None))
        pos = match.end()
    env = TARGET | {"python_full_version": python, "implementation_version": python, "extra": extra}
    pos = 0

    def atom(depth):
        nonlocal pos
        if depth > 20 or pos >= len(parts):
            raise ValueError("依赖条件缺失或嵌套超限")
        if parts[pos] == "(":
            pos += 1
            answer = group("or", depth+1)
            if pos >= len(parts) or parts[pos] != ")":
                raise ValueError("依赖条件括号不完整")
            pos += 1
            return answer
        if pos+2 >= len(parts):
            raise ValueError("依赖条件不完整")
        left, op = parts[pos:pos+2]
        pos += 2
        if op == "not" and pos+1 < len(parts) and parts[pos] == "in":
            op = "not in"
            pos += 1
        if op not in {*COMPARE, "~=", "in", "not in"} or pos >= len(parts):
            raise ValueError("依赖条件比较符无效")
        right = parts[pos]
        pos += 1
        return _condition((left, right), op, env)

    def group(logic, depth):
        read = (lambda: group("and", depth)) if logic == "or" else (lambda: atom(depth))
        values = [read()]
        while pos < len(parts) and parts[pos] == logic:
            advance()
            values.append(read())
        return _joint(values, either=logic == "or")

    def advance():
        nonlocal pos
        pos += 1

    answer = group("or", 0)
    if pos != len(parts):
        raise ValueError("依赖条件没有完整解析")
    return answer


@dataclass(frozen=True)
class Dependency:
    name: str
    extras: tuple
    spec: str
    marker: str


def requirement(text):
    if len(text) > 4096:
        raise ValueError("依赖声明超限")
    head, sep, tail = text.partition(";")
    match = re.fullmatch(rf"\s*({NAME})(?:\s*\[([^\]]+)\])?\s*([^@;]*)", head)
    if not match or (sep and not tail.strip()):
        raise ValueError("不接受直接 URL 或不完整依赖声明")
    extras = tuple(normalized(item.strip()) for item in (match[2] or "").split(",") if item.strip())
    if any(not re.fullmatch(NAME, extra) for extra in extras) or len(set(extras)) != len(extras):
        raise ValueError("依赖 extras 无效")
    return Dependency(normalized(match[1]), extras, match[3].strip(), tail.strip())


def check_dependencies(pins, metadata, python):
    requested = {name: {""} for name in pins}
    # Every locked distribution is present. Extras can only be added finitely from
    # the selected distributions' declarations, including when dependencies cycle.
    for _ in range(65):
        changed = False
        for name, (provides, constraints) in metadata.items():
            active = sorted(requested[name])
            if not set(active) - {""} <= provides:
                raise ValueError(f"{name} 未提供请求的 extras")
            for dep in constraints:
                matching = [marker_is_true(dep.marker, python=python, extra=extra) for extra in active]
                if True not in matching:
                    if None in matching:
                        raise ValueError(f"{name} 的条件依赖需要未声明的系统值")
                    continue
                if dep.name not in pins or not matches(pins[dep.name], dep.spec):
                    raise ValueError(f"{name} 的有效依赖 {dep.name} 未被准确锁定")
                if not set(dep.extras) <= requested[dep.name]:
                    requested[dep.name].update(dep.extras)
                    changed = True
                    if sum(map(len, requested.values())) > len(pins)+64:
                        raise ValueError("依赖 extras 闭包超限")
        if not changed:
            return
    raise ValueError("依赖闭包未收敛")
