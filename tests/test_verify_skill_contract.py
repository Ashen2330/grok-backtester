"""Offline contract between the verification skill and the page.

Reads ``.cursor/skills/verify-grok-backtester/SKILL.md`` and checks it against
``app.py`` and the helper it names. No browser and no network.
"""

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".cursor" / "skills" / "verify-grok-backtester" / "SKILL.md"
APP = ROOT / "app.py"

# Roles in the Drive table. ``summary`` is an expander, not a button.
_ROLE_WORDS = ("heading", "textbox", "button", "summary", "radio")
_BUTTON_CALLS = {"button", "download_button"}
_TEXTBOX_CALLS = {"text_input", "text_area"}
_PATCH_CALLS = {
    "patch",
    "setattr",
    "monkeypatch",
    "MagicMock",
    "Mock",
    "AsyncMock",
    "NonCallableMock",
    "PropertyMock",
    "create_autospec",
    "stub",
}


def test_drive_role_names_match_the_page():
    roles = _drive_roles(SKILL.read_text(encoding="utf-8"))
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    headings = _string_literals(tree, skip_docstrings=True)
    buttons = _button_labels(tree)
    textboxes = _textbox_labels(tree)
    expanders = _expander_labels(tree)

    assert roles["heading"], "Drive role table has no heading"
    assert roles["button"], "Drive role table has no button"
    assert roles["textbox"], "Drive role table has no textbox"
    assert roles["summary"], "Drive role table has no expander"

    missing_headings = [
        name for name in roles["heading"] if not any(_literal_has_phrase(literal, name) for literal in headings)
    ]
    missing_buttons = [name for name in roles["button"] if name not in buttons]
    missing_textboxes = [name for name in roles["textbox"] if name not in textboxes]
    missing_expanders = [name for name in roles["summary"] if name not in expanders]
    assert missing_headings == [], f"heading names missing from app.py literals: {missing_headings}"
    assert missing_buttons == [], f"button names are not button labels in app.py: {missing_buttons}; found {sorted(buttons)}"
    assert missing_textboxes == [], f"textbox names are not text input labels in app.py: {missing_textboxes}; found {sorted(textboxes)}"
    assert missing_expanders == [], f"expander names are not passed to st.expander: {missing_expanders}; found {sorted(expanders)}"


def test_helper_subcommands_match_argparse_choices():
    invocations = _helper_invocations(_section(SKILL.read_text(encoding="utf-8"), "Helpers"))
    script = _verify_script(invocations)
    choices = _argparse_choices(script.read_text(encoding="utf-8"))
    listed = {token for _script, tokens in invocations for token in tokens}
    assert choices == listed, f"argparse choices {sorted(choices)} != Helpers commands {sorted(listed)}"


def test_evidence_directory_and_secrets_file_are_gitignored():
    for path in (".verify-evidence/", ".streamlit/secrets.toml"):
        result = subprocess.run(
            ["git", "check-ignore", "-v", "--", path],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, f"{path} is not ignored:\n{result.stdout}{result.stderr}"
        assert path in result.stdout.split(), result.stdout


def test_verify_script_does_not_monkeypatch_or_stub_load_bars():
    invocations = _helper_invocations(_section(SKILL.read_text(encoding="utf-8"), "Helpers"))
    script = _verify_script(invocations)
    tree = ast.parse(script.read_text(encoding="utf-8"))
    problems = _load_bars_stubs(tree)
    assert problems == [], "scripts/verify.py monkeypatches or stubs load_bars:\n" + "\n".join(problems)


def _section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\s*$", text, re.M)
    assert match is not None, f"SKILL.md has no ## {heading} section"
    rest = text[match.end() :]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def _drive_roles(text: str) -> dict[str, list[str]]:
    """Second column of the Drive role table, grouped by accessibility role."""
    lines = [line.strip() for line in _section(text, "Drive").splitlines()]
    header_at = next((i for i, line in enumerate(lines) if line.startswith("|") and "Role and name" in line), None)
    assert header_at is not None, "Drive section has no role table"
    roles = {role: [] for role in _ROLE_WORDS}
    saw_row = False
    for line in lines[header_at + 1 :]:
        if not line.startswith("|"):
            break
        if re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?", line):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        assert len(cells) >= 2, f"role table row is missing the name column: {line}"
        saw_row = True
        for role, names in _role_names(cells[1]).items():
            roles[role].extend(names)
    assert saw_row, "Drive role table has no rows"
    return roles


def _role_names(cell: str) -> dict[str, list[str]]:
    """Backtick names that follow each role word.

    Parentheses are notes (``fresh value `0050.TW` ``, ``group `View` ``) and
    are not widget names. Parentheses inside a backtick name, such as
    ``Download trades (CSV)``, stay part of that name.
    """
    found = {role: [] for role in _ROLE_WORDS}
    current = None
    index = 0
    while index < len(cell):
        if cell[index] == "(":
            depth = 1
            index += 1
            while index < len(cell) and depth:
                if cell[index] == "(":
                    depth += 1
                elif cell[index] == ")":
                    depth -= 1
                index += 1
            continue
        if cell[index] == "`":
            end = cell.find("`", index + 1)
            assert end > index, f"unclosed backtick in role cell: {cell}"
            if current is not None:
                found[current].append(cell[index + 1 : end])
            index = end + 1
            continue
        match = re.match(r"\b(heading|textbox|button|summary|radio)\b", cell[index:])
        if match and (index == 0 or not (cell[index - 1].isalnum() or cell[index - 1] == "_")):
            current = match.group(1)
            index += match.end()
            continue
        index += 1
    return found


def _helper_invocations(section: str) -> list[tuple[str, list[str]]]:
    invocations = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line.startswith("python ") or "verify.py" not in line:
            continue
        tokens = line.split()
        script_at = next(i for i, token in enumerate(tokens) if "verify.py" in token)
        script = tokens[script_at].strip("`")
        positionals = []
        for token in tokens[script_at + 1 :]:
            if token.startswith("[") or token.startswith("-") or token.endswith("]"):
                continue
            positionals.append(token.strip("`"))
        assert positionals, f"helper line has no subcommand: {line}"
        invocations.append((script, positionals))
    assert invocations, "Helpers section lists no verify.py commands"
    return invocations


def _verify_script(invocations: list[tuple[str, list[str]]]) -> Path:
    scripts = {script for script, _tokens in invocations}
    assert len(scripts) == 1, f"Helpers names more than one script: {sorted(scripts)}"
    relative = scripts.pop()
    path = (ROOT / relative).resolve()
    assert path.is_file(), f"Helpers script does not exist: {relative}"
    assert path.name == "verify.py" and path.parent.name == "scripts", path
    return path


def _argparse_choices(source: str) -> set[str]:
    found: set[str] = set()
    saw = False
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or _call_attr(node.func) != "add_argument":
            continue
        for keyword in node.keywords:
            if keyword.arg != "choices":
                continue
            saw = True
            values = _literal_strings(keyword.value)
            assert values is not None, "argparse choices must be a list of string literals"
            found |= values
    assert saw, "verify.py does not pass choices= to argparse"
    return found


def _string_literals(tree: ast.AST, skip_docstrings: bool) -> list[str]:
    skipped = _docstring_ids(tree) if skip_docstrings else set()
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
            values.append(node.value)
    return values


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()

    def consider(body: list[ast.stmt]) -> None:
        if not body or not isinstance(body[0], ast.Expr):
            return
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            ids.add(id(value))

    consider(tree.body if isinstance(tree, ast.Module) else [])
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            consider(node.body)
    return ids


def _literal_has_phrase(literal: str, phrase: str) -> bool:
    if not phrase:
        return False
    if literal == phrase:
        return True
    start = 0
    while True:
        index = literal.find(phrase, start)
        if index < 0:
            return False
        before = literal[index - 1] if index else ""
        after_at = index + len(phrase)
        after = literal[after_at] if after_at < len(literal) else ""
        before_ok = not before or not (before.isalnum() or before == "_")
        after_ok = not after or not (after.isalnum() or after == "_")
        if before_ok and after_ok:
            return True
        start = index + len(phrase)


def _button_labels(tree: ast.AST) -> set[str]:
    """String literals used as button labels, including the built-in name table.

    ``_tap(col, name, ...)`` passes the label through. When ``name`` is bound by
    ``for ... in`` over a constant such as ``_BUILTINS``, the label is the
    string in that constant, not the mentions in the module docstring.
    """
    bindings = _module_bindings(tree)
    labels: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            expr = _button_label_expr(node)
            if expr is not None:
                labels |= _direct_strings(expr, bindings)
        if isinstance(node, ast.For):
            bound = _binding_paths(node.target)
            for child in ast.walk(node):
                if not isinstance(child, ast.Call):
                    continue
                expr = _button_label_expr(child)
                if isinstance(expr, ast.Name) and expr.id in bound:
                    labels |= _strings_at(node.iter, bound[expr.id], bindings)
    return labels


def _button_label_expr(call: ast.Call) -> ast.AST | None:
    kind = _call_attr(call.func)
    if kind in _BUTTON_CALLS:
        if call.args:
            return call.args[0]
        for keyword in call.keywords:
            if keyword.arg == "label":
                return keyword.value
        return None
    # _tap(col, label, key, help, selected, callback, args=())
    if kind == "_tap" and len(call.args) >= 2:
        return call.args[1]
    return None


def _textbox_labels(tree: ast.AST) -> set[str]:
    labels: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_attr(node.func) not in _TEXTBOX_CALLS:
            continue
        expr = None
        if node.args:
            expr = node.args[0]
        else:
            for keyword in node.keywords:
                if keyword.arg == "label":
                    expr = keyword.value
        if expr is not None:
            labels |= _direct_strings(expr, {})
    return labels


def _expander_labels(tree: ast.AST) -> set[str]:
    labels: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "expander":
            continue
        if not isinstance(func.value, ast.Name) or func.value.id != "st":
            continue
        expr = node.args[0] if node.args else None
        if expr is None:
            for keyword in node.keywords:
                if keyword.arg == "label":
                    expr = keyword.value
        if expr is not None:
            values = _literal_strings(expr)
            if values:
                labels |= values
    return labels


def _module_bindings(tree: ast.AST) -> dict[str, ast.AST]:
    bindings: dict[str, ast.AST] = {}
    if not isinstance(tree, ast.Module):
        return bindings
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    bindings[target.id] = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            bindings[stmt.target.id] = stmt.value
    return bindings


def _binding_paths(target: ast.AST) -> dict[str, tuple[int, ...]]:
    found: dict[str, tuple[int, ...]] = {}

    def walk(node: ast.AST, path: tuple[int, ...]) -> None:
        if isinstance(node, ast.Name):
            found[node.id] = path
        elif isinstance(node, (ast.Tuple, ast.List)):
            for index, elt in enumerate(node.elts):
                walk(elt, path + (index,))

    walk(target, ())
    return found


def _strings_at(node: ast.AST, path: tuple[int, ...], bindings: dict[str, ast.AST]) -> set[str]:
    """Strings at ``path`` inside each item of a list, tuple, or ``zip(...)``."""
    node = _unwrap(node, bindings)
    if isinstance(node, ast.Call) and _call_attr(node.func) == "zip":
        if not path:
            return set()
        index, rest = path[0], path[1:]
        if index >= len(node.args):
            return set()
        return _strings_at(node.args[index], rest, bindings)
    if not path:
        return _direct_strings(node, bindings)
    if isinstance(node, (ast.Tuple, ast.List)):
        found: set[str] = set()
        index, rest = path[0], path[1:]
        for elt in node.elts:
            elt = _unwrap(elt, bindings)
            if isinstance(elt, (ast.Tuple, ast.List)) and index < len(elt.elts):
                found |= _strings_at(elt.elts[index], rest, bindings)
        return found
    return set()


def _direct_strings(node: ast.AST, bindings: dict[str, ast.AST]) -> set[str]:
    node = _unwrap(node, bindings)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _direct_strings(node.body, bindings) | _direct_strings(node.orelse, bindings)
    return set()


def _unwrap(node: ast.AST, bindings: dict[str, ast.AST]) -> ast.AST:
    seen: set[str] = set()
    while isinstance(node, ast.Name) and node.id in bindings and node.id not in seen:
        seen.add(node.id)
        node = bindings[node.id]
    return node


def _literal_strings(node: ast.AST) -> set[str] | None:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return {node.value}
        return None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        found: set[str] = set()
        for elt in node.elts:
            part = _literal_strings(elt)
            if part is None:
                return None
            found |= part
        return found
    if isinstance(node, ast.IfExp):
        left = _literal_strings(node.body)
        right = _literal_strings(node.orelse)
        if left is None or right is None:
            return None
        return left | right
    return None


def _call_attr(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def _dotted(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        base = _dotted(func.value)
        return f"{base}.{func.attr}" if base else func.attr
    return ""


def _load_bars_stubs(tree: ast.AST) -> list[str]:
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "load_bars":
            problems.append(f"line {node.lineno}: defines load_bars")
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if _target_is_load_bars(target):
                    problems.append(f"line {node.lineno}: assigns load_bars")
        elif isinstance(node, ast.AnnAssign) and _target_is_load_bars(node.target):
            problems.append(f"line {node.lineno}: assigns load_bars")
        elif isinstance(node, ast.AugAssign) and _target_is_load_bars(node.target):
            problems.append(f"line {node.lineno}: assigns load_bars")
        elif isinstance(node, (ast.For, ast.AsyncFor)) and _target_is_load_bars(node.target):
            problems.append(f"line {node.lineno}: binds load_bars")
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None and _target_is_load_bars(item.optional_vars):
                    problems.append(f"line {node.lineno}: binds load_bars")
        elif isinstance(node, ast.Call) and _is_patch_call(node.func) and _call_targets_load_bars(node):
            problems.append(f"line {node.lineno}: patches load_bars")
    return problems


def _target_is_load_bars(target: ast.AST) -> bool:
    if isinstance(target, ast.Name):
        return target.id == "load_bars"
    if isinstance(target, ast.Attribute):
        return target.attr == "load_bars"
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_target_is_load_bars(elt) for elt in target.elts)
    if isinstance(target, ast.Starred):
        return _target_is_load_bars(target.value)
    return False


def _is_patch_call(func: ast.AST) -> bool:
    parts = [part for part in _dotted(func).split(".") if part]
    if not parts:
        return False
    if parts[-1] in _PATCH_CALLS:
        return True
    # patch.object / patch.dict, and monkeypatch.setattr (setattr is already above).
    return any(part in {"patch", "mock", "monkeypatch", "stub"} for part in parts)


def _call_targets_load_bars(call: ast.Call) -> bool:
    nodes = list(call.args)
    nodes.extend(keyword.value for keyword in call.keywords)
    for node in nodes:
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and child.id == "load_bars":
                return True
            if isinstance(child, ast.Attribute) and child.attr == "load_bars":
                return True
            if (
                isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and _string_targets_load_bars(child.value)
            ):
                return True
    return False


def _string_targets_load_bars(value: str) -> bool:
    if value == "load_bars":
        return True
    return re.fullmatch(r"[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)*\.load_bars", value) is not None
