import os

from zlr import annotate, chunking, context

FILE = "\n".join(f"line {i}" for i in range(1, 21)) + "\n"   # line 1 .. line 20
DIFF = """=== COMMITS ===
abc change

=== DIFF ===
diff --git a/src/a.py b/src/a.py
--- a/src/a.py
+++ b/src/a.py
@@ -9,3 +9,3 @@
 line 9
-old 10
+line 10
 line 11
"""


def reader(text):
    return lambda path: text if path == "src/a.py" else None


def test_context_added_before_first_hunk():
    out = context.add(DIFF, reader(FILE))
    assert context.NOTE in out
    assert out.index(context.NOTE) < out.index("@@ -9,3")
    assert "    1  line 1" in out and "   20  line 20" in out


def test_mismatched_file_gets_no_context():
    stale = FILE.replace("line 10", "something else")
    assert context.add(DIFF, reader(stale)) == DIFF
    assert context.add(DIFF, lambda p: None) == DIFF


def test_long_file_gets_windows():
    long = "\n".join(f"line {i}" for i in range(1, 2001)) + "\n"
    diff = DIFF.replace("@@ -9,3 +9,3 @@", "@@ -1009,3 +1009,3 @@").replace(
        "line 9", "line 1009").replace("+line 10", "+line 1010").replace(" line 11", " line 1011")
    out = context.add(diff, reader(long), pad=5, max_lines=300)
    assert " 1005  line 1005" in out and " 1015  line 1015" in out
    assert "    1  line 1\n" not in out


def test_chunking_and_numbering_still_work():
    out = annotate.annotate(context.add(DIFF, reader(FILE)))
    chunks, _ = chunking.build_chunks(out, lambda s: len(s) // 4, 4000)
    assert len(chunks) == 1
    assert "   10 +line 10" in chunks[0]      # hunk lines still numbered
    assert "   10  line 10" in chunks[0]      # context lines unchanged


def test_reader_stays_inside_root(tmp_path):
    (tmp_path / "ok.py").write_text("x\n")
    outside = tmp_path.parent / "outside-secret.txt"
    outside.write_text("secret\n")
    (tmp_path / "link").symlink_to(outside)
    read = context.working_tree_reader(str(tmp_path))
    assert read("ok.py") == "x\n"
    assert read("../outside-secret.txt") is None
    assert read("link") is None
    os.unlink(outside)
