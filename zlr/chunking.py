"""Split a review input into per-file chunks.

Measured 2026-08-15 in qwen-2.5-localreview: reviewing a whole branch diff in
one prompt made every model tested miss a planted bug (2 hits in 9 cases);
reviewing one file at a time found it 9 times in 9. That result is
model-independent, so it carries over unchanged.

The input is built by zat.env's review-external.sh:

    === COMMITS ===
    <git log --oneline>

    === DIFF ===
    diff --git a/... b/...

Everything before the first "diff --git" line is the preamble. It is small and
says why the change was made, so it is repeated in every chunk.

Token counting is a callable (the running server's /tokenize in production),
so chunk budgets are exact for whichever model is loaded.
"""

DIFF_HEADER = "diff --git "
HUNK_HEADER = "@@ "

# Upper bound on generations per review. Past this many files, adjacent files
# are packed together; one generation per file stops paying for itself.
MAX_CHUNKS = 48

# The preamble is repeated per chunk; cap its share of the chunk budget.
PREAMBLE_FRACTION = 4

# Role markers, BOS and the generation prompt are added by the chat template
# and are not in the counts below. Tokenizing pieces separately also loses a
# token or two at each seam.
TEMPLATE_MARGIN = 256


def split_preamble(text):
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(DIFF_HEADER):
            return "\n".join(lines[:i]), "\n".join(lines[i:])
    return "", text


def split_by_file(body):
    parts, cur = [], []
    for line in body.split("\n"):
        if line.startswith(DIFF_HEADER) and cur:
            parts.append("\n".join(cur))
            cur = [line]
        else:
            cur.append(line)
    if cur:
        parts.append("\n".join(cur))
    return [p for p in parts if p.strip()]


def split_by_hunk(file_diff, fits):
    """Split one file's diff into pieces that satisfy fits(), repeating the
    file header on each so the model always knows which file it is reading."""
    lines = file_diff.split("\n")
    first = next((i for i, l in enumerate(lines) if l.startswith(HUNK_HEADER)), None)
    if first is None:
        return [file_diff]
    header = "\n".join(lines[:first])
    hunks, cur = [], []
    for line in lines[first:]:
        if line.startswith(HUNK_HEADER) and cur:
            hunks.append("\n".join(cur))
            cur = [line]
        else:
            cur.append(line)
    if cur:
        hunks.append("\n".join(cur))
    pieces, batch = [], []
    for h in hunks:
        cand = batch + [h]
        if batch and not fits(header + "\n" + "\n".join(cand)):
            pieces.append(header + "\n" + "\n".join(batch))
            batch = [h]
        else:
            batch = cand
    if batch:
        pieces.append(header + "\n" + "\n".join(batch))
    return pieces


def pack(pieces, max_chunks, fits):
    """Merge adjacent pieces down to at most max_chunks groups. fits() is a
    hard bound: when it cannot be met, more groups are returned."""
    if len(pieces) <= max_chunks:
        return pieces
    per_group = -(-len(pieces) // max_chunks)
    out, group = [], []
    for p in pieces:
        cand = group + [p]
        if group and (len(cand) > per_group or not fits("\n".join(cand))):
            out.append("\n".join(group))
            group = [p]
        else:
            group = cand
    if group:
        out.append("\n".join(group))
    return out


def _truncate_lines(text, limit, count):
    """Longest line-prefix of text within limit tokens (binary search)."""
    lines = text.split("\n")
    lo, hi = 0, len(lines)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if count("\n".join(lines[:mid])) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return "\n".join(lines[:lo])


def build_chunks(user_input, count, budget, max_chunks=MAX_CHUNKS):
    """Split user_input into chunk texts of at most `budget` tokens each.

    budget is what one request may spend on the user message: the slot's
    context minus the system prompt and the output reserve. Returns
    (chunks, notes); notes are human-readable stderr lines.
    """
    notes = []
    budget -= TEMPLATE_MARGIN
    if budget <= 0:
        return [], ["No room for input after the system prompt and output reserve"]

    def fits(t):
        return count(t) <= budget

    preamble, body = split_preamble(user_input)
    files = split_by_file(body) if body.startswith(DIFF_HEADER) else []

    if not files:
        if fits(user_input):
            text = user_input
        else:
            text = _truncate_lines(user_input, budget, count)
            notes.append("Input has no diff headers and was truncated to fit")
        return ([text] if text.strip() else []), notes

    if preamble.strip():
        cap = budget // PREAMBLE_FRACTION
        if count(preamble) > cap:
            preamble = _truncate_lines(preamble, cap, count)
            notes.append("Commit list truncated to keep per-chunk cost down")
        preamble += "\n"
    else:
        preamble = ""
    file_budget = budget - count(preamble)

    def fits_file(t):
        return count(t) <= file_budget

    pieces = []
    for fd in files:
        if fits_file(fd):
            pieces.append(fd)
            continue
        for piece in split_by_hunk(fd, fits_file):
            if not fits_file(piece):
                piece = _truncate_lines(piece, file_budget, count)
                notes.append("A single hunk exceeded the chunk budget and was truncated")
            if piece.strip():
                pieces.append(piece)

    packed = pack(pieces, max_chunks, fits_file)
    if len(packed) < len(pieces):
        notes.append(f"{len(files)} files packed into {len(packed)} chunks")
    return [preamble + p for p in packed if p.strip()], notes
