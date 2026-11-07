# chatAgent terminal capture — source from ~/.zshrc
#
# Install:
#   python3 -m backend.app.capture.db init
#   echo "source $(pwd)/backend/app/capture/zsh_hook.zsh" >> ~/.zshrc
#
# Captures per command: cmd, cwd, exit_code, start_ts, end_ts, git_repo, session_id.
# Does NOT capture stdout/stderr — PTY tapping + privacy filtering is a later stream.

zmodload zsh/datetime
autoload -Uz add-zsh-hook

# Make `backend.app.capture.record` importable regardless of user's cwd.
__chatagent_root="${0:A:h:h:h:h}"
export PYTHONPATH="${__chatagent_root}${PYTHONPATH:+:${PYTHONPATH}}"

: "${CHATAGENT_SESSION:=$$-$EPOCHSECONDS}"
export CHATAGENT_SESSION

__chatagent_preexec() {
  # $1 is the typed command
  __chatagent_cmd="$1"
  __chatagent_start="$EPOCHREALTIME"
}

__chatagent_precmd() {
  local exit_code=$?                                # must be first
  [[ -z "$__chatagent_cmd" ]] && return $exit_code

  local cmd="$__chatagent_cmd" end="$EPOCHREALTIME" start="$__chatagent_start"
  local cwd="$PWD" repo
  repo="$(git -C "$PWD" rev-parse --show-toplevel 2>/dev/null)"
  unset __chatagent_cmd

  # Run in a disowned background job (&!) so zsh doesn't print job/pid/"done" noise.
  CHATAGENT_CMD="$cmd" CHATAGENT_CWD="$cwd" CHATAGENT_REPO="$repo" \
    CHATAGENT_EXIT="$exit_code" CHATAGENT_START="$start" CHATAGENT_END="$end" \
    CHATAGENT_SID="$CHATAGENT_SESSION" \
    python3 -m backend.app.capture.record </dev/null >/dev/null 2>&1 &!
}

add-zsh-hook preexec __chatagent_preexec
add-zsh-hook precmd __chatagent_precmd
