# MNEMOS terminal capture — source from ~/.bashrc
#
# Install:
#   python3 -m app.terminal.db init
#   echo "source $(pwd)/app/terminal/bash_hook.sh" >> ~/.bashrc
#
# Records successful commands (exit 0), deduped by normalized command (global):
# updates last_ts/use_count instead of inserting repeats. Filters noise like `clear`.
# Captures: cmd, cwd, exit_code, first/last_ts, git_repo, session_id, shell.
# Does NOT capture stdout/stderr.
# Requires bash >= 5.0 (uses $EPOCHREALTIME).

# Make `app.terminal.record` importable regardless of user's cwd.
__mnemos_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PYTHONPATH="${__mnemos_root}${PYTHONPATH:+:${PYTHONPATH}}"

: "${MNEMOS_SESSION:=${CHATAGENT_SESSION:-$$-$EPOCHSECONDS}}"
export MNEMOS_SESSION

__mnemos_preexec() {
  case "$BASH_COMMAND" in __mnemos_*|__chatagent_*) return ;; esac
  [[ -n "$COMP_LINE" ]] && return
  [[ "$BASH_COMMAND" == "$PROMPT_COMMAND" ]] && return
  __mnemos_cmd="$BASH_COMMAND"
  __mnemos_start="$EPOCHREALTIME"
}

__mnemos_postexec() {
  local exit=$?
  [[ -z "$__mnemos_cmd" ]] && return $exit

  if [[ "$exit" -ne 0 ]]; then
    unset __mnemos_cmd
    return $exit
  fi
  local norm="$__mnemos_cmd"
  norm="${norm#"${norm%%[![:space:]]*}"}"
  norm="${norm%"${norm##*[![:space:]]}"}"
  if [[ "${norm,,}" == "clear" ]]; then
    unset __mnemos_cmd
    return $exit
  fi

  local cmd="$__mnemos_cmd" end="$EPOCHREALTIME" start="$__mnemos_start"
  local cwd="$PWD" repo
  repo="$(git -C "$PWD" rev-parse --show-toplevel 2>/dev/null)"
  unset __mnemos_cmd
  CHATAGENT_CMD="$cmd" CHATAGENT_CWD="$cwd" CHATAGENT_REPO="$repo" \
    CHATAGENT_EXIT="$exit" CHATAGENT_START="$start" CHATAGENT_END="$end" \
    CHATAGENT_SID="$MNEMOS_SESSION" CHATAGENT_SHELL="bash" \
    MNEMOS_DB="${MNEMOS_DB:-${CHATAGENT_DB:-}}" \
    python3 -m app.terminal.record </dev/null >/dev/null 2>&1 &
  disown
  return $exit
}

trap '__mnemos_preexec' DEBUG
PROMPT_COMMAND="__mnemos_postexec${PROMPT_COMMAND:+;${PROMPT_COMMAND}}"
