from zlr import annotate, chunking, hints

DIFF = """=== COMMITS ===
abc fix

=== DIFF ===
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,1 +1,2 @@
 x = 1
+y = 2
diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -1,1 +1,2 @@
 z = 1
+w = 2
"""


def test_hints_follow_marker_and_reach_every_chunk():
    text = hints.add(annotate.annotate(DIFF))
    assert text.index(hints.HINTS) > text.index("=== DIFF ===")
    chunks, _ = chunking.build_chunks(text, lambda s: len(s) // 4, 4000)
    assert len(chunks) == 2
    assert all(hints.HINTS in c and annotate.NOTE in c for c in chunks)


def test_hints_without_marker_lead():
    assert hints.add("diff --git a/x b/x\n").startswith(hints.HINTS)
