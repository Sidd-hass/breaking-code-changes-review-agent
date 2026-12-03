"""Line-level helpers for unified diffs: which lines did a PR add, and where."""

import re
from typing import Dict, Iterator, Set, Tuple

DIFF_HEADER_RE = re.compile(r"^diff --git a/(.*) b/(.*)$")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def iter_changed_lines(diff_text: str) -> Iterator[Tuple[str, str, int, str]]:
    """Yield (file_path, sign, new_line_number, content) for every added ("+") or removed ("-") line.

    Removed lines report the new-file line where they used to be. Text without hunk headers
    (a bare snippet) is treated as entirely added, with no file.
    """
    if "@@" not in diff_text:
        for idx, line in enumerate(diff_text.splitlines(), start=1):
            if line.startswith("-"):
                yield "", "-", idx, line[1:]
            else:
                yield "", "+", idx, line[1:] if line.startswith("+") else line
        return

    current_file = ""
    new_line = 0
    in_hunk = False
    for line in diff_text.splitlines():
        header = DIFF_HEADER_RE.match(line)
        if header:
            current_file = header.group(2)
            in_hunk = False
            continue
        hunk = HUNK_RE.match(line)
        if hunk:
            new_line = int(hunk.group(1))
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            yield current_file, "+", new_line, line[1:]
            new_line += 1
        elif line.startswith("-"):
            yield current_file, "-", new_line, line[1:]
        elif line.startswith("\\"):
            continue  # "\ No newline at end of file"
        else:
            new_line += 1


def iter_added_lines(diff_text: str) -> Iterator[Tuple[str, int, str]]:
    """Yield (file_path, new_line_number, content) for every added line."""
    for path, sign, line_no, content in iter_changed_lines(diff_text):
        if sign == "+":
            yield path, line_no, content


def added_lines_by_file(diff_text: str) -> Dict[str, Set[int]]:
    """Map each changed file to the set of line numbers the diff adds (new-file numbering)."""
    result: Dict[str, Set[int]] = {}
    for path, line_no, _ in iter_added_lines(diff_text):
        if path:
            result.setdefault(path, set()).add(line_no)
    return result
