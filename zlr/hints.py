"""Review guidance added to the user message, aimed at measured mistakes.

Across seven rounds of blind precision judging (December 2026), most
invalid findings fell into a few kinds: a name reported undefined or not
imported that is defined outside the hunk; a check reported missing when a
guard sits nearby; a claim about what a shell or jq construct does that is
wrong; and findings that conclude, in their own text, that the code is
fine. zat.env owns the system prompt, so this goes in the user message,
after the diff marker.
"""

DIFF_MARKER = "=== DIFF ==="
HINTS = """(Before reporting, check each finding against these rules.
- The diff shows only a few lines around each change. A name that is not
  defined or imported in the diff is usually defined elsewhere in the file;
  do not report it as undefined unless the diff removes its definition.
- Before reporting a missing check, look for a guard in the lines shown
  around the change, and in the caller if the diff shows it.
- Report a problem only if you can name the input or condition that
  triggers it and the wrong result it causes.
- If your reasoning concludes the code is correct or already handled,
  do not report it.)"""


def add(user_input):
    """Insert the hints after the diff marker, or at the top without one."""
    if DIFF_MARKER in user_input:
        return user_input.replace(DIFF_MARKER, f"{DIFF_MARKER}\n{HINTS}", 1)
    return f"{HINTS}\n{user_input}"
