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
# Headless agy cannot ask before running a shell command, so it silently refuses any command
# that no allow rule covers (and often stops with no edits). This script passes session-only
# permission rules: common build, test and read-only commands are allowed; committing, pushing,
# other branch changes, deletes, sudo and network tools are denied (deny wins over allow).
#
# Env: AGY (path to agy), AGY_MODE (default auto), AGY_TIMEOUT (default 20m; round_minutes
# still kills the whole process group if this is longer), AGY_ALLOW / AGY_DENY (extra rules
# separated by ";", e.g. AGY_ALLOW="command(cargo);command(./gradlew)").
set -eu
task=${1:?usage: agy_worker.sh TASK_FILE [MODEL]}
model=${2:-}
agy=${AGY:-$(command -v agy 2>/dev/null || echo "$HOME/.local/bin/agy")}
if [ ! -x "$agy" ]; then
  echo "agy_worker: agy not found (set AGY or install the Antigravity CLI)" >&2
  exit 127
fi

# Quota used up: stop now (exit 75) instead of letting agy fail slowly, so the bridge can hand the
# task to fallback_worker_command. Skipped when `agy usage` fails or prints something unexpected.
case "$model" in
  claude*|gpt*|GPT*) pool="Claude and GPT" ;;
  *) pool="Gemini" ;;
esac
spent=$("$agy" usage 2>/dev/null </dev/null | awk -F '\t' -v pool="$pool" \
  'index($1, pool) == 1 && $3 == "0%" { print $2 " (resets " $4 ")"; exit }') || spent=""
if [ -n "$spent" ]; then
  echo "agy_worker: agy quota used up: $pool models, $spent" >&2
  exit 75
fi

allow="command(ls);command(cat);command(head);command(tail);command(wc);command(grep);command(rg)
command(find);command(sort);command(diff);command(pwd)
command(git status);command(git diff);command(git log);command(git show);command(git ls-files);command(git grep)
command(go);command(gofmt);command(make);command(cargo);command(swift);command(dotnet)
command(npm);command(npx);command(pnpm);command(yarn);command(bun);command(node);command(deno);command(tsc)
command(python);command(python3);command(pytest);command(uv);command(ruby);command(bundle);command(php);command(composer)
${AGY_ALLOW:-}"
deny="command(git push);command(git commit);command(git reset);command(git checkout);command(git switch)
command(git branch);command(git rebase);command(git merge);command(git clean);command(git worktree);command(git remote)
command(rm -rf);command(rm -r);command(sudo);command(curl);command(wget);command(ssh);command(scp)
${AGY_DENY:-}"

# "a;b\nc" -> "a","b","c" (JSON strings; rules never need quotes, but escape them anyway)
json_list() {
  printf '%s\n' "$1" | tr ';' '\n' | sed -e 's/^ *//' -e 's/ *$//' -e '/^$/d' \
    -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/^/"/' -e 's/$/"/' | paste -sd, -
}
settings="{\"permissions\":{\"allow\":[$(json_list "$allow")],\"deny\":[$(json_list "$deny")]}}"

prompt="Complete the task below. Edit files only inside the current directory. Do not commit, push, or delete branches.

$(cat "$task")"
set -- -p "$prompt" --mode "${AGY_MODE:-auto}" --print-timeout "${AGY_TIMEOUT:-20m}" --output-format text \
  --settings "$settings"
if [ -n "$model" ]; then
  set -- "$@" --model "$model"
fi
exec "$agy" "$@" </dev/null
