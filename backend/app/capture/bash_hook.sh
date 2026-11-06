# chatAgent terminal capture — source from ~/.bashrc
#
# Install:
#   python3 -m backend.app.capture.db init
#   echo "source $(pwd)/backend/app/capture/bash_hook.sh" >> ~/.bashrc
#
# Captures per command: cmd, cwd, exit_code, start_ts, end_ts, git_repo, session_id.
# Does NOT capture stdout/stderr — PTY tapping + privacy filtering is a later stream.
# Requires bash >= 5.0 (uses $EPOCHREALTIME).

# Make `backend.app.capture.record` importable regardless of user's cwd.
__chatagent_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
export PYTHONPATH="${__chatagent_root}${PYTHONPATH:+:${PYTHONPATH}}"

: "${CHATAGENT_SESSION:=$$-$EPOCHSECONDS}"
export CHATAGENT_SESSION

__chatagent_preexec() {
  # Skip our own hook frames, tab completion, and the PROMPT_COMMAND itself.
  case "$BASH_COMMAND" in __chatagent_*) return ;; esac
  [[ -n "$COMP_LINE" ]] && return
  [[ "$BASH_COMMAND" == "$PROMPT_COMMAND" ]] && return
  __chatagent_cmd="$BASH_COMMAND"
  __chatagent_start="$EPOCHREALTIME"
}

__chatagent_postexec() {
  local exit=$?                                # must be first
  [[ -z "$__chatagent_cmd" ]] && return $exit
  local cmd="$__chatagent_cmd" end="$EPOCHREALTIME" start="$__chatagent_start"
  local cwd="$PWD" repo
  repo="$(git -C "$PWD" rev-parse --show-toplevel 2>/dev/null)"
  unset __chatagent_cmd
  CHATAGENT_CMD="$cmd" CHATAGENT_CWD="$cwd" CHATAGENT_REPO="$repo" \
    CHATAGENT_EXIT="$exit" CHATAGENT_START="$start" CHATAGENT_END="$end" \
    CHATAGENT_SID="$CHATAGENT_SESSION" \
    python3 -m backend.app.capture.record </dev/null >/dev/null 2>&1 &
  disown                                       # fire-and-forget; never block the prompt
  return $exit
}

trap '__chatagent_preexec' DEBUG
PROMPT_COMMAND="__chatagent_postexec${PROMPT_COMMAND:+;${PROMPT_COMMAND}}"
