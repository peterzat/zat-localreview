"""Number the lines of a unified diff with their new-file line numbers.

A finding is only useful at the line it names, and counting forward from a
hunk header is error-prone for a model: in the December 2026 screen, Gemma 4
put every needle finding one or two lines past the planted bug. With each
line carrying its number, the model copies a number instead of counting.

Only hunk bodies change. File headers and "@@" lines are untouched, so
chunking (which keys on "diff --git " and "@@ ") works on the result.
"""

import re

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
DIFF_MARKER = "=== DIFF ==="
NOTE = ("(Each diff line is prefixed with its line number in the new file; "
        "removed lines have none. Cite these numbers.)")
WIDTH = 5


def number_lines(text):
    out, n = [], None
    for line in text.split("\n"):
        m = HUNK.match(line)
        if m:
            n = int(m.group(1))
            out.append(line)
        elif line.startswith("diff --git "):
            n = None
            out.append(line)
        elif n is None or line.startswith("\\"):  # outside a hunk, or "\ No newline"
            out.append(line)
        elif line.startswith(("+", " ")):
            out.append(f"{n:>{WIDTH}} {line}")
            n += 1
        elif line.startswith("-"):
            out.append(f"{'':>{WIDTH}} {line}")
        else:  # not a hunk line: the hunk ended
            n = None
            out.append(line)
    return "\n".join(out)


def annotate(user_input):
    """Number the diff and say so where the diff begins."""
    body = number_lines(user_input)
    if DIFF_MARKER in body:
        return body.replace(DIFF_MARKER, f"{DIFF_MARKER}\n{NOTE}", 1)
    return f"{NOTE}\n{body}"
