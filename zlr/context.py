"""Show the model the file around each change, not only the diff hunks.

Measured December 2026: across five rounds of blind precision judging,
the most common reason a finding was wrong was missing context. The model
sees three lines around each hunk, so it reports a name as undefined when
it is defined earlier in the file, or a missing check when the guard sits
just outside the hunk. A local reviewer can read the files the diff
touches (zat.env's cloud reviewers get only the diff), so each file's diff
is preceded by the new version of the file: all of it when short, windows
around the hunks otherwise.

Context is added only when the file read back matches the diff's new side
line for line at every hunk. When it does not (a `/codereview external`
range whose new side is not the working tree, or a planted-bug haystack),
the file gets no context rather than misleading context.
"""

import re

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
NOTE = ("(File context: the new version of this file around the change, for "
        "reference only. Review the diff below; report a problem in unchanged "
        "code only if the change causes or exposes it.)")


def new_side(file_diff):
    """[(new line number, text)] for every context and added line."""
    out, n = [], None
    for line in file_diff.split("\n"):
        m = HUNK.match(line)
        if m:
            n = int(m.group(1))
        elif n is None or line.startswith("\\"):
            continue
        elif line.startswith(("+", " ")):
            out.append((n, line[1:]))
            n += 1
        elif not line.startswith("-"):
            n = None
    return out


def target_path(file_diff):
    m = re.search(r"^\+\+\+ b/(.+)$", file_diff, re.M)
    return m.group(1).strip() if m else None


def matches(lines, file_diff):
    """True when every new-side diff line is at its stated number in lines."""
    side = new_side(file_diff)
    if not side:
        return False
    for n, text in side:
        if n < 1 or n > len(lines) or lines[n - 1].rstrip() != text.rstrip():
            return False
    return True


def excerpt(lines, file_diff, pad, max_lines):
    """Numbered excerpt: the whole file if it has at most max_lines lines,
    else windows of pad lines around each hunk, capped at max_lines."""
    if len(lines) <= max_lines:
        keep = range(1, len(lines) + 1)
    else:
        wanted = set()
        for n, _ in new_side(file_diff):
            wanted.update(range(max(1, n - pad), min(len(lines), n + pad) + 1))
        keep = sorted(wanted)[:max_lines]
    out, prev = [], None
    for n in keep:
        if prev is not None and n != prev + 1:
            out.append("  ...")
        out.append(f"{n:>5}  {lines[n - 1]}")
        prev = n
    return "\n".join(out)


def add(user_input, read, pad=40, max_lines=300):
    """Insert a context block before each file's first hunk. read(path)
    returns the file's text or None. Files that cannot be read or do not
    match their diff are left as they are."""
    parts = re.split(r"(?m)^(?=diff --git )", user_input)
    out = []
    for part in parts:
        if not part.startswith("diff --git "):
            out.append(part)
            continue
        path = target_path(part)
        text = read(path) if path else None
        lines = text.split("\n") if text is not None else None
        if lines and lines[-1] == "":
            lines = lines[:-1]
        if not lines or not matches(lines, part):
            out.append(part)
            continue
        m = re.search(r"(?m)^@@ ", part)
        block = f"{NOTE}\n{excerpt(lines, part, pad, max_lines)}\n(End of file context; the diff follows.)\n"
        out.append(part[:m.start()] + block + part[m.start():])
    return "".join(out)


def working_tree_reader(root, max_bytes=1 << 20):
    """read(path) for files under root (the repo under review): regular
    files only, inside root, at most max_bytes."""
    import os
    root = os.path.realpath(root)

    def read(path):
        full = os.path.realpath(os.path.join(root, path))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return None
        try:
            if os.path.getsize(full) > max_bytes:
                return None
            with open(full, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return None
    return read
