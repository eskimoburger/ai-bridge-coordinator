#!/bin/sh
# Run one bridge task with the Antigravity CLI (agy) in headless mode.
#
#   worker_command: /full/path/to/scripts/agy_worker.sh {task_file} {model}
#   model: gemini-4-hydrogen-high        # `agy models` lists the choices
#
# The bridge runs this inside the task's git worktree. agy reads the task text from the prompt,
# edits files there and exits; the bridge then runs verify_command. Uses the unmodified agy CLI
# with your own login and quota (Antigravity terms allow headless use called from another tool).
#
# Env: AGY (path to agy), AGY_MODE (default auto), AGY_TIMEOUT (default 20m; round_minutes
# still kills the whole process group if this is longer).
set -eu
task=${1:?usage: agy_worker.sh TASK_FILE [MODEL]}
model=${2:-}
agy=${AGY:-$(command -v agy 2>/dev/null || echo "$HOME/.local/bin/agy")}
if [ ! -x "$agy" ]; then
  echo "agy_worker: agy not found (set AGY or install the Antigravity CLI)" >&2
  exit 127
fi
prompt="Complete the task below. Edit files only inside the current directory. Do not commit, push, or delete branches.

$(cat "$task")"
set -- -p "$prompt" --mode "${AGY_MODE:-auto}" --print-timeout "${AGY_TIMEOUT:-20m}" --output-format text
if [ -n "$model" ]; then
  set -- "$@" --model "$model"
fi
exec "$agy" "$@" </dev/null
