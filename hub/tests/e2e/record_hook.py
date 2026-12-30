"""The e2e harness's only PreToolUse hook: allow the step and write it down (tool name, input, time), one JSON line per
call into the file named by argv[1]. Exit 0 with no output = Claude Code's default, which runs the step."""
import json
import sys
import time

try:
    ev = json.load(sys.stdin)
except ValueError:
    ev = {}
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(json.dumps({"ts": time.time(), "tool_name": ev.get("tool_name"), "tool_input": ev.get("tool_input")}) + "\n")
sys.exit(0)
