# MNEMOS terminal capture — source from ~/.zshrc
#
# Install:
#   python3 -m app.terminal.db init
#   echo "source $(pwd)/app/terminal/hook_zshrc" >> ~/.zshrc
#   source ~/.zshrc
#
# After editing this hook, run `source ~/.zshrc` (or open a new terminal) to apply.
#
# Records successful commands (exit 0), deduped by normalized command (global):
# updates last_ts/use_count instead of inserting repeats. Filters noise like `clear`.
# Captures: cmd, cwd, exit_code, first/last_ts, git_repo, session_id, shell.
# Does NOT capture stdout/stderr.
#
# Shell: zsh (uses preexec/precmd hooks via add-zsh-hook).
# For bash, use app/terminal/bash_hook.sh instead.

zmodload zsh/datetime
autoload -Uz add-zsh-hook

# Make `app.terminal.record` importable regardless of user's cwd.
__mnemos_root="${0:A:h:h:h}"
export PYTHONPATH="${__mnemos_root}${PYTHONPATH:+:${PYTHONPATH}}"

: "${MNEMOS_SESSION:=${CHATAGENT_SESSION:-$$-$EPOCHSECONDS}}"
export MNEMOS_SESSION

__mnemos_preexec() {
  __mnemos_cmd="$1"
  __mnemos_start="$EPOCHREALTIME"
}

__mnemos_precmd() {
  local exit_code=$?
  [[ -z "$__mnemos_cmd" ]] && return $exit_code

  if (( exit_code != 0 )); then
    unset __mnemos_cmd
    return $exit_code
  fi
  local __cmd_norm="${${__mnemos_cmd##[[:space:]]#}%%[[:space:]]#}"
  if [[ "${__cmd_norm:l}" == "clear" ]]; then
    unset __mnemos_cmd
    return $exit_code
  fi

  local cmd="$__mnemos_cmd" end="$EPOCHREALTIME" start="$__mnemos_start"
  local cwd="$PWD" repo
  repo="$(git -C "$PWD" rev-parse --show-toplevel 2>/dev/null)"
  unset __mnemos_cmd

  CHATAGENT_CMD="$cmd" CHATAGENT_CWD="$cwd" CHATAGENT_REPO="$repo" \
    CHATAGENT_EXIT="$exit_code" CHATAGENT_START="$start" CHATAGENT_END="$end" \
    CHATAGENT_SID="$MNEMOS_SESSION" CHATAGENT_SHELL="zsh" \
    MNEMOS_DB="${MNEMOS_DB:-${CHATAGENT_DB:-}}" \
    python3 -m app.terminal.record </dev/null >/dev/null 2>&1 &!
}

add-zsh-hook preexec __mnemos_preexec
add-zsh-hook precmd __mnemos_precmd
