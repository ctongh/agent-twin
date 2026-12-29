"""Stand-in for `claude -p` in tests: answers from stdin without any model.

As a responder it answers "BRIEFED" when the prompt carries a brief, else
"PLAIN". As a judge (prompt contains "Answer A:") it picks the BRIEFED side.
"""
import sys

prompt = sys.stdin.read()
if "Answer A:" in prompt:
    a = prompt.split("Answer A:", 1)[1].split("Answer B:", 1)[0]
    print("A" if "BRIEFED" in a else "B")
elif "<<<BRIEF" in prompt:
    print("BRIEFED answer")
else:
    print("PLAIN answer")
