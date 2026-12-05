"""Per-file chunking. A word count stands in for the tokenizer."""

from zlr import chunking


def count(text):
    return len(text.split())


def file_diff(name, n_hunks=1, lines_per_hunk=5):
    out = [f"diff --git a/{name} b/{name}", f"--- a/{name}", f"+++ b/{name}"]
    for h in range(n_hunks):
        out.append(f"@@ -{h * 10 + 1},3 +{h * 10 + 1},4 @@")
        out += [f"+line {h} {i} word word" for i in range(lines_per_hunk)]
    return "\n".join(out)


def framed(*files, commits="abc123 do a thing"):
    return f"=== COMMITS ===\n{commits}\n\n=== DIFF ===\n" + "\n".join(files)


def test_one_chunk_per_file_with_preamble():
    text = framed(file_diff("a.py"), file_diff("b.py"))
    chunks, notes = chunking.build_chunks(text, count, budget=10_000)
    assert len(chunks) == 2
    assert all(c.startswith("=== COMMITS ===") for c in chunks)
    assert "a/a.py" in chunks[0] and "a/b.py" in chunks[1]
    assert "a/b.py" not in chunks[0]


def test_oversize_file_split_by_hunk_keeps_header():
    big = file_diff("big.py", n_hunks=6, lines_per_hunk=40)
    budget = chunking.TEMPLATE_MARGIN + 600
    chunks, _ = chunking.build_chunks(framed(big), count, budget=budget)
    assert len(chunks) > 1
    for c in chunks:
        assert "+++ b/big.py" in c
        assert count(c) <= budget - chunking.TEMPLATE_MARGIN


def test_single_hunk_over_budget_is_truncated_not_dropped():
    big = file_diff("huge.py", n_hunks=1, lines_per_hunk=500)
    budget = chunking.TEMPLATE_MARGIN + 300
    chunks, notes = chunking.build_chunks(framed(big), count, budget=budget)
    assert chunks and all(count(c) <= 300 for c in chunks)
    assert any("truncated" in n for n in notes)


def test_many_files_packed_under_cap():
    files = [file_diff(f"f{i}.py") for i in range(100)]
    chunks, notes = chunking.build_chunks(framed(*files), count, budget=100_000,
                                          max_chunks=10)
    assert len(chunks) <= 10
    assert sum(c.count("diff --git") for c in chunks) == 100
    assert any("packed" in n for n in notes)


def test_no_diff_headers_reviewed_whole():
    chunks, _ = chunking.build_chunks("eval(input())", count, budget=10_000)
    assert chunks == ["eval(input())"]


def test_no_budget():
    chunks, notes = chunking.build_chunks(framed(file_diff("a.py")), count, budget=10)
    assert chunks == [] and notes
