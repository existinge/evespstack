#!/usr/bin/env python3
"""Comment guard: fail on inline code comments.

The why belongs in the code (a clear name or type) or in a test, not in prose
next to the code. Directives that tools read (noqa, eslint-disable, ...) are
allowed, but only in their real form - prose cannot ride after a directive.

Usage:
  python scripts/comment_guard.py FILE...
  python scripts/comment_guard.py --base <git-ref> [--root DIR] [PATH...]   # only NEW comments

Exit 0 when clean, 1 when a comment is found, 2 on usage error.

This guard is a HEURISTIC text scan, not a parser. For JS/TS it skips strings,
template literals and regex literals, so a comment hidden inside a regex
(e.g. /'/; // x) is still found, and it handles the Annex B `<!--` / `-->`
line comments; it handles multi-line template literals and Ruby =begin/=end
blocks. It can still be fooled: a Python triple-quoted block used as a comment,
and similar unusual forms are known limits. For strict enforcement use the
language linters (Biome/ESLint for JS/TS, tokenize for Python).

For .html/.htm it flags HTML comments (`<!-- -->`, the `--!>` short close, and
an unterminated comment to EOF) and JS `//` / `/* */` comments inside `<script>`
blocks, whose body is scanned as JS (so a `<!-- -->` inside a JS string is not
mistaken for an HTML comment). CSS comments in `<style>` are NOT scanned.
A file with no token rule is a SKIP, not a pass: a file with no rule is
reported as skipped (in both FILE and --base mode) instead of reading as clean.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

COMMENT_TOKENS = {
    ".py": ("#",), ".rb": ("#", "=begin"), ".sh": ("#",), ".ps1": ("#",),
    ".toml": ("#",), ".yaml": ("#",), ".yml": ("#",),
    ".js": ("//", "/*"), ".jsx": ("//", "/*"), ".ts": ("//", "/*"),
    ".tsx": ("//", "/*"), ".mts": ("//", "/*"), ".cts": ("//", "/*"),
    ".mjs": ("//", "/*"), ".cjs": ("//", "/*"),
    ".go": ("//", "/*"), ".rs": ("//", "/*"), ".c": ("//", "/*"),
    ".h": ("//", "/*"), ".cc": ("//", "/*"), ".cpp": ("//", "/*"),
    ".java": ("//", "/*"), ".kt": ("//", "/*"),
}

HTML_EXTS = {".html", ".htm"}

# A comment is allowed only if the WHOLE comment matches one of these. The
# patterns are full-string (`$`) so a directive cannot smuggle trailing prose.
HASH_ALLOW = [
    re.compile(r"^#!/\S*(\s+\S+)*$"),                               # shebang
    re.compile(r"^#\s*-\*-.*-\*-$"),                                # coding cookie
    re.compile(r"^#\s*(noqa|nosec)(\s*:\s*\S+)?$"),                 # noqa / nosec
    re.compile(r"^#\s*(fmt|pylint|mypy|ruff|isort|coverage|type|pragma)\s*:\s*\S+$"),
    re.compile(r"^#\s*(region|endregion)(\s+\S+)?$"),
]

SLASH_ALLOW = [
    re.compile(r"^//\s*eslint-(disable|enable)(-next-line|-line)?(\s+[@\w/.\-]+){0,5}$"),
    re.compile(r"^//\s*(@ts-(ignore|expect-error|nocheck|check)|prettier-ignore|region(\s+\S+)?|endregion)$"),
    re.compile(r"^//\s*istanbul\s+ignore(\s+\w+)?$"),
    re.compile(r"^//\s*(jshint\s+\S+|biome-ignore(\s+\w+)?)$"),
]

GUIDANCE = (
    "Put the why in the code (a clear name or type) or in a test, not in prose "
    "next to the code. Tool directives (noqa, eslint-disable, ...) are allowed. "
    "This is a heuristic text scan, not a parser, so a clean result is not "
    "exhaustive: JS regex-vs-division is guessed from the previous token, and a "
    "Python triple-quoted block used as a comment can slip. Use ESLint/Biome "
    "for JS/TS and tokenize for Python when you need strict enforcement."
)


def is_allowed(comment_text: str) -> bool:
    s = " ".join(comment_text.split())
    if len(s) > 96:
        return False
    if s.startswith("/*") and s.endswith("*/"):
        s = "// " + s[2:-2].strip()
    return any(rx.match(s) for rx in HASH_ALLOW + SLASH_ALLOW)


def find_comments(text: str, tokens: tuple[str, ...]) -> list[tuple[int, int]]:
    """Return (start, end) offsets of comment spans, skipping string literals."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if "=begin" in tokens and text.startswith("=begin", i) and (i == 0 or text[i - 1] == "\n"):
            m = re.search(r"(?m)^=end\b", text[i:])
            tail = n if not m else i + m.end()
            j = text.find("\n", tail)
            spans.append((i, j if j >= 0 else n))
            i = j if j >= 0 else n
            continue
        if ch in ("'", '"', "`"):
            if ch != "`" and text.startswith(ch * 3, i):
                j = text.find(ch * 3, i + 3)
                i = n if j < 0 else j + 3
                continue
            j = i + 1
            while j < n:
                c = text[j]
                if c == "\\":
                    j += 2
                    continue
                if c == ch:
                    break
                if c == "\n" and ch != "`":  # template literals span lines
                    break
                j += 1
            i = j + 1
            continue
        if "#" in tokens and ch == "#":
            j = text.find("\n", i)
            spans.append((i, j if j >= 0 else n))
            i = j if j >= 0 else n
            continue
        if "//" in tokens and ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            spans.append((i, j if j >= 0 else n))
            i = j if j >= 0 else n
            continue
        if "/*" in tokens and ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            end = n if j < 0 else j + 2
            spans.append((i, end))
            i = end
            continue
        i += 1
    return spans


JS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".mjs", ".cjs"}

# After these characters a '/' begins a regex literal, not a division.
REGEX_BEFORE_CHARS = set("(,=:[!&|?{};+-*%~^<>")
REGEX_BEFORE_WORDS = {
    "return", "typeof", "instanceof", "in", "of", "new", "delete",
    "void", "do", "else", "yield", "await", "case",
}


def _regex_allowed(src: str, i: int) -> bool:
    k = i - 1
    while k >= 0 and src[k] in " \t\r\n":
        k -= 1
    if k < 0:
        return True
    ch = src[k]
    # postfix ++ / -- means the following '/' is division, not a regex
    if k >= 1 and src[k - 1] == ch and ch in "+-":
        return False
    if ch in REGEX_BEFORE_CHARS:
        return True
    if ch.isalnum() or ch in "_$":
        m = k
        while m >= 0 and (src[m].isalnum() or src[m] in "_$"):
            m -= 1
        return src[m + 1 : k + 1] in REGEX_BEFORE_WORDS
    return False


def _skip_regex(src: str, i: int) -> int:
    n = len(src)
    j = i + 1
    in_class = False
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            return j
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < n and src[j].isalpha():
                j += 1
            return j
        j += 1
    return n


def _skip_quoted(src: str, i: int, quote: str) -> int:
    """Skip a '...' / "..." string. If there is no closing quote before a raw
    newline the quote was not a real string (e.g. it sits inside a regex such as
    /'/): treat it as one char (return i+1) so the rest of the line, which may
    hold a comment, is still scanned instead of being swallowed."""
    n = len(src)
    j = i + 1
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == quote:
            return j + 1
        if c == "\n":
            return i + 1
        j += 1
    return i + 1


def _at_line_start(src: str, i: int) -> bool:
    j = src.rfind("\n", 0, i)
    return src[j + 1 : i].strip() == ""


def _scan_template_expr(src: str, j: int, spans: list[tuple[int, int]]) -> int:
    n = len(src)
    depth = 1
    while j < n:
        c = src[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            j += 1
            if depth == 0:
                return j
            continue
        elif c == "/" and j + 1 < n and src[j + 1] == "/":
            e = src.find("\n", j)
            e = n if e < 0 else e
            spans.append((j, e))
            j = e
            continue
        elif c == "/" and j + 1 < n and src[j + 1] == "*":
            e = src.find("*/", j + 2)
            e = n if e < 0 else e + 2
            spans.append((j, e))
            j = e
            continue
        elif c == "<" and src.startswith("<!--", j):
            e = src.find("\n", j)
            e = n if e < 0 else e
            spans.append((j, e))
            j = e
            continue
        elif c == "-" and src.startswith("-->", j) and _at_line_start(src, j):
            e = src.find("\n", j)
            e = n if e < 0 else e
            spans.append((j, e))
            j = e
            continue
        elif c in ("'", '"'):
            j = _skip_quoted(src, j, c)
            continue
        elif c == "`":
            j = _skip_template(src, j, spans)
            continue
        elif c == "/" and _regex_allowed(src, j):
            j = _skip_regex(src, j)
            continue
        j += 1
    return n


def _skip_template(src: str, i: int, spans: list[tuple[int, int]]) -> int:
    n = len(src)
    j = i + 1
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "`":
            return j + 1
        if c == "$" and j + 1 < n and src[j + 1] == "{":
            j = _scan_template_expr(src, j + 2, spans)
            continue
        j += 1
    return n


def find_js_comments(src: str) -> list[tuple[int, int]]:
    """Comment spans in JS/TS: `//`, `/* */`, and the Annex B `<!--` / `-->`
    line comments. Skips strings, template literals and regex literals, so a
    comment hidden inside a regex (e.g. /'/; // x) is still found."""
    spans: list[tuple[int, int]] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j))
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            end = n if j < 0 else j + 2
            spans.append((i, end))
            i = end
            continue
        if c == "<" and src.startswith("<!--", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j))
            i = j
            continue
        if c == "-" and src.startswith("-->", i) and _at_line_start(src, i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j))
            i = j
            continue
        if c in ("'", '"'):
            i = _skip_quoted(src, i, c)
            continue
        if c == "`":
            i = _skip_template(src, i, spans)
            continue
        if c == "/" and _regex_allowed(src, i):
            i = _skip_regex(src, i)
            continue
        i += 1
    return spans


def _starts_tag(text: str, i: int, name: str) -> bool:
    if text[i] != "<":
        return False
    if text[i + 1 : i + 1 + len(name)].lower() != name:
        return False
    k = i + 1 + len(name)
    if k >= len(text):
        return False
    return text[k] in "/>" or text[k].isspace()


def _tag_end(text: str, i: int) -> int | None:
    """Index just past the '>' of a start tag, ignoring '>' inside quotes."""
    n = len(text)
    j = i + 1
    quote = ""
    while j < n:
        c = text[j]
        if quote:
            if c == quote:
                quote = ""
        elif c in ("'", '"'):
            quote = c
        elif c == ">":
            return j + 1
        j += 1
    return None


def _find_end_tag(text: str, start: int, name: str) -> tuple[int, int] | None:
    """Find `</name` + optional whitespace + `>`; return (tag_start, past_gt)."""
    low = text.lower()
    needle = "</" + name
    j = start
    n = len(text)
    while True:
        k = low.find(needle, j)
        if k < 0:
            return None
        m = k + len(needle)
        while m < n and text[m] in " \t\r\n\f":
            m += 1
        if m < n and text[m] == ">":
            return k, m + 1
        j = k + 2


def _html_comment_end(text: str, start: int) -> int:
    """Index past an HTML comment; close is `-->` or `--!>`, else run to EOF."""
    n = len(text)
    i = start
    while i < n:
        if text.startswith("--!>", i):
            return i + 4
        if text.startswith("-->", i):
            return i + 3
        i += 1
    return n


def find_html_comments(text: str) -> list[tuple[int, int]]:
    """Comments in an .html/.htm file: HTML `<!-- -->` (including the `--!>`
    short close and an unterminated comment to EOF), plus JS comments inside
    <script> blocks, whose body is scanned by find_js_comments (so a `<!-- -->`
    inside a JS string is not mistaken for an HTML comment). <style> is skipped.
    """
    spans: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        if text.startswith("<!--", i):
            end = _html_comment_end(text, i + 4)
            spans.append((i, end))
            i = end
            continue
        if text[i] == "<":
            if _starts_tag(text, i, "script") or _starts_tag(text, i, "style"):
                name = "script" if _starts_tag(text, i, "script") else "style"
                open_end = _tag_end(text, i)
                if open_end is None:
                    i += len(name) + 1
                    continue
                close = _find_end_tag(text, open_end, name)
                body_end = close[0] if close else n
                if name == "script":
                    for s, e in find_js_comments(text[open_end:body_end]):
                        spans.append((open_end + s, open_end + e))
                i = close[1] if close else n
                continue
            # any other tag: skip its (quote-aware) attributes, so a `<style` or
            # `<!--` inside an attribute value cannot hide the rest of the page
            nxt = text[i + 1 : i + 2]
            if nxt and (nxt.isalpha() or nxt in "/!?"):
                end = _tag_end(text, i)
                if end is not None:
                    i = end
                    continue
        i += 1
    spans.sort()
    return spans


def line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _token_ext(path: str) -> bool:
    ext = Path(path).suffix.lower()
    return ext in COMMENT_TOKENS or ext in HTML_EXTS


def scan_text(path: str, text: str, only_lines: set[int] | None = None) -> list[str]:
    """only_lines None means every line; otherwise keep a comment when any of
    its lines was added (so a line added inside an open block is still caught)."""
    ext = Path(path).suffix.lower()
    if ext in HTML_EXTS:
        spans = find_html_comments(text)
    elif ext in JS_EXTS:
        spans = find_js_comments(text)
    else:
        tokens = COMMENT_TOKENS.get(ext)
        if not tokens:
            return []
        spans = find_comments(text, tokens)
    findings = []
    for start, end in spans:
        line = line_of(text, start)
        if only_lines is not None:
            last = line_of(text, max(start, end - 1))
            if not any(l in only_lines for l in range(line, last + 1)):
                continue
        snippet = " ".join(text[start:end].split())[:120]
        if is_allowed(snippet):
            continue
        findings.append(f"{path}:{line}: comment: {snippet}")
    return findings


def scan_files(paths: list[str]) -> tuple[list[str], list[str]]:
    """Return (findings, skipped). A path with no token rule is a SKIP."""
    findings: list[str] = []
    skipped: list[str] = []
    for p in paths:
        if not _token_ext(p):
            skipped.append(p)
            continue
        try:
            text = Path(p).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            findings.append(f"{p}: unreadable: {exc}")
            continue
        findings.extend(scan_text(p, text))
    return findings, skipped


def _git(root: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", root, "-c", "core.quotepath=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def _unquote_git_path(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        body, out, i = raw[1:-1], [], 0
        while i < len(body):
            c = body[i]
            if c == "\\" and i + 1 < len(body):
                out.append({"n": "\n", "t": "\t", "\\": "\\", '"': '"'}.get(body[i + 1], body[i + 1]))
                i += 2
            else:
                out.append(c)
                i += 1
        raw = "".join(out)
    return raw[2:] if raw.startswith("b/") else raw


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _parse_added_lines(diff_text: str) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
    current: str | None = None
    newline = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            path = _unquote_git_path(raw[4:])
            current = None if path == "/dev/null" else path
            if current is not None:
                added.setdefault(current, set())
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            newline = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            if current is not None:
                added[current].add(newline)
            newline += 1
        elif raw.startswith(" "):
            newline += 1
    return added


def scan_staged(root: str, paths: list[str]) -> tuple[list[str], list[str]]:
    scope = paths or ["."]
    has_head = _git(root, "rev-parse", "--verify", "HEAD").returncode == 0
    base_ref = "HEAD" if has_head else EMPTY_TREE
    diff = _git(root, "diff", "--cached", "--unified=0", "--no-color", base_ref, "--", *scope)
    if diff.returncode != 0:
        raise SystemExit(f"comment-guard: git diff --cached failed: {diff.stderr.strip()}")

    added = _parse_added_lines(diff.stdout)
    findings: list[str] = []
    skipped: list[str] = []
    for path, lines in added.items():
        if not lines:
            continue
        if not _token_ext(path):
            skipped.append(path)
            continue
        blob = _git(root, "show", f":{path}")
        if blob.returncode != 0:
            findings.append(f"{path}: cannot read staged content ({blob.stderr.strip()})")
            continue
        findings.extend(scan_text(path, blob.stdout, only_lines=lines))
    return findings, skipped


def scan_base(root: str, base: str, paths: list[str]) -> tuple[list[str], list[str]]:
    """Only the comment lines ADDED since *base* (the NEW comments).

    Reads the whole new file and keeps comments whose start line is an added
    line, so a line added inside an already-open block comment is still caught.
    Untracked files count as entirely new.
    """
    scope = paths or ["."]
    diff = _git(root, "diff", "--unified=0", "--no-color", base, "--", *scope)
    if diff.returncode != 0:
        raise SystemExit(f"comment-guard: git diff failed: {diff.stderr.strip()}")

    added: dict[str, set[int] | None] = dict(_parse_added_lines(diff.stdout))

    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "--", *scope)
    for p in untracked.stdout.splitlines():
        added[p] = None

    findings: list[str] = []
    skipped: list[str] = []
    for path, lines in added.items():
        if not _token_ext(path):
            skipped.append(path)
            continue
        full = Path(root) / path
        try:
            text = full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        findings.extend(scan_text(path, text, only_lines=lines))
    return findings, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="comment_guard.py", description=__doc__)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--base", default=None, help="git ref: only check lines added since it")
    ap.add_argument("--staged", action="store_true", help="only check staged lines (pre-commit)")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)

    if args.staged and args.base:
        ap.error("choose either --staged or --base, not both")

    skipped: list[str] = []
    if args.staged:
        findings, skipped = scan_staged(args.root, args.paths)
    elif args.base:
        findings, skipped = scan_base(args.root, args.base, args.paths)
    elif args.paths:
        findings, skipped = scan_files(args.paths)
    else:
        ap.error("give FILE..., --staged, or --base <ref>")

    for f in findings:
        print(f, file=sys.stderr)
    for p in skipped:
        print(f"comment-guard: no rule for {p} (skipped)", file=sys.stderr)
    if findings:
        print(f"comment-guard: {len(findings)} comment(s). {GUIDANCE}", file=sys.stderr)
        return 1
    if skipped:
        print(f"comment-guard: clean, but {len(skipped)} file(s) skipped (no rule).")
        return 0
    print("comment-guard: clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
