from zlr import annotate, chunking

DIFF = """=== COMMITS ===
abc fix

=== DIFF ===
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -10,4 +10,5 @@ def f():
 x = 1
-y = 2
+y = 3
+z = 4
 return x
@@ -40 +41 @@
-old
+new
\\ No newline at end of file
diff --git a/b.sh b/b.sh
new file mode 100644
--- /dev/null
+++ b/b.sh
@@ -0,0 +1,2 @@
+#!/bin/sh
++++ not a header
"""


def test_numbers_new_file_lines():
    out = annotate.number_lines(DIFF).split("\n")
    assert "   10  x = 1" in out
    assert "      -y = 2" in out
    assert "   11 +y = 3" in out
    assert "   12 +z = 4" in out
    assert "   13  return x" in out
    assert "   41 +new" in out
    assert "\\ No newline at end of file" in out
    assert "    2 ++++ not a header" in out


def test_headers_untouched():
    out = annotate.number_lines(DIFF).split("\n")
    for h in ("diff --git a/a.py b/a.py", "--- a/a.py", "+++ b/a.py",
              "@@ -10,4 +10,5 @@ def f():", "--- /dev/null", "+++ b/b.sh",
              "new file mode 100644"):
        assert h in out


def test_note_after_diff_marker_and_chunks_still_split():
    text = annotate.annotate(DIFF)
    assert text.index(annotate.NOTE) == text.index("=== DIFF ===") + len("=== DIFF ===\n")
    chunks, _ = chunking.build_chunks(text, lambda s: len(s) // 4, 4000)
    assert len(chunks) == 2
    assert all(annotate.NOTE in c for c in chunks)


def test_without_marker_note_leads():
    assert annotate.annotate("diff --git a/x b/x\n").startswith(annotate.NOTE)
