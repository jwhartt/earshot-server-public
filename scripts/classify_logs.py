"""Summarize recent Docker logs without reproducing potentially sensitive content.

Legacy socketserver tracebacks are grouped by their exception header. A truncated
or unrecognized traceback is not assumed benign. Counts are heuristic indicators.
"""
import re
import sys


def classify(lines):
    disconnects = unexpected = 0
    pending = False
    expected = re.compile(r"^(?:ConnectionResetError|BrokenPipeError|ConnectionAbortedError):")
    exception_end = re.compile(r"^[\w.]+(?:Error|Exception|Interrupt|Exit):")
    indicator = re.compile(r"\b(?:error|exception|traceback|fatal)\b|permission denied|database is locked|(?:Error|Exception):|\bfailed\b", re.I)
    for raw in lines:
        line = raw.strip()
        if line == "HTTP client disconnected":
            if pending:
                unexpected += 1
                pending = False
            disconnects += 1
        elif line.startswith("Exception occurred during processing of request") or line.startswith("Traceback (most recent call last):"):
            # The socketserver header and Traceback line belong to one event.
            if pending and line.startswith("Exception occurred"):
                unexpected += 1
            pending = True
        elif pending and exception_end.match(line):
            if expected.match(line):
                disconnects += 1
            else:
                unexpected += 1
            pending = False
        elif not pending and indicator.search(line):
            unexpected += 1
    if pending:
        unexpected += 1
    return disconnects, unexpected


if __name__ == "__main__":
    disconnects, unexpected = classify(sys.stdin)
    print(f"Expected client disconnects: {disconnects}")
    print(f"Unexpected indicators: {unexpected}")
