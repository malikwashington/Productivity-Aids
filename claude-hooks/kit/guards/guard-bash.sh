#!/usr/bin/env bash
# guard-bash.sh - PreToolUse gate for the Bash tool. Fails CLOSED: any internal error blocks.
#
# Wire (settings.json -> hooks.PreToolUse, matcher "Bash"):
#   bash "$CLAUDE_PROJECT_DIR/.claude/hooks/kit/guards/guard-bash.sh"      (timeout 10)
# Needs: node on PATH, guard_context.js + guards.json + hard-deny.json beside this file.
#
# For EVERY caller it refuses: a hard-deny.json match; `$`, backticks, <( >( (all three outside a quoted
# heredoc body, which bash does not expand) and here-strings;
# subshells, grouping and comments; more than one heredoc or an unquoted heredoc delimiter;
# a word whose resolved file name is a credential file (guards.json credentialFileNames, plus
# their dotted/dashed/prefixed/suffixed forms); xargs/eval/exec/source; find with an action flag;
# shopt and shell-state builtins; a short list of writers/downloaders (tee, dd, certutil, ...).
# Each segment is expanded by bash itself in a locked subshell, so globs and quoting are judged
# the way bash would run them.
#
# PIPELINE agents (guards.json pipelineAgents; never relaxed by dev mode) may only run
# `node`/`python` on an existing script in the FIRST reviewedScriptDirs entry, optionally fed by
# `echo '<payload>' |`, joined only by &&. Every --out/--output/--file/-o value must resolve
# under outputRoot. No other redirect, no cd, no glob that expanded.
#
# ORCHESTRATOR and other agents: interpreters run only scripts from the reviewed dirs
# (powershellScriptDirs, shellScriptDirs, reviewedScriptDirs); git -c/config-write/submodule/
# remote-add are refused; subagents may not add/commit/stash/tag; rm/mv/cp/mkdir/touch must stay
# inside the project and never touch the project root or protectedPaths; file redirects and
# git add/commit need dev mode (see dev-mode.ps1), and a redirect obeys the same containment.

CEILING=1000000
LINE_CEILING=16000
COMMAND=''
# any status other than allow/refuse is an internal failure and must fail closed
trap 'rc=$?; if (( rc != 0 && rc != 2 )); then printf "guard-bash: BLOCKED. the guard failed internally (status %s) and fails closed\n" "$rc" >&2; exit 2; fi' EXIT

refuse() {
  local rule=$1 advice=$2 extra
  shift 2
  printf 'guard-bash: BLOCKED. %s\n' "$rule" >&2
  local shown=${COMMAND//$'\n'/\\n}
  (( ${#shown} > 400 )) && shown="${shown:0:400}... [${#COMMAND} characters]"
  printf '  command: %s\n' "$shown" >&2
  for extra in "$@"; do printf '  %s\n' "$extra" >&2; done
  printf '%s\n' "$advice" >&2
  exit 2
}

under() { [[ $1 == "$2"/* ]]; }

# under_dirs <lowercased absolute path> <newline-separated project-relative dirs>
under_dirs() {
  local d
  while IFS= read -r d; do
    [[ -n $d ]] || continue
    under "$1" "$REPO_LC/${d,,}" && return 0
  done <<<"$2"
  return 1
}

list_words() { local d out=''; while IFS= read -r d; do [[ -n $d ]] && out+="$d/, "; done <<<"$1"; printf '%s' "${out%, }"; }

resolve_path() {
  local p=${2//\\//} rest out='' seg
  case $p in
    [A-Za-z]:*) rest=${p:2}; [[ -z $rest || $rest == /* ]] || rest=/$rest; p=/${p:0:1}$rest ;;
    /cygdrive/[A-Za-z]) p=${p#/cygdrive} ;;
    /cygdrive/[A-Za-z]/*) p=${p#/cygdrive} ;;
    '~') p=$HOME ;;
    '~/'*) p=$HOME${p:1} ;;
  esac
  [[ $p == /* ]] || p=$1/$p
  rest=$p
  while [[ -n $rest ]]; do
    seg=${rest%%/*}
    if [[ $rest == */* ]]; then rest=${rest#*/}; else rest=''; fi
    case $seg in ''|.) ;; ..) out=${out%/*} ;; *) out+=/$seg ;; esac
  done
  REPLY=$out; [[ -n $REPLY ]] || REPLY=/
  REPLY_LC=${REPLY,,}
}

read_payload() {
  raw=$(cat; printf x); raw=${raw%x}
  (( ${#raw} == 0 )) && refuse "no hook payload on stdin" "Run the hook from the Bash PreToolUse dispatcher, which pipes the payload JSON in."
  (( ${#raw} > CEILING )) && refuse "the payload exceeds the ceiling of $CEILING characters; it was not parsed" "Shorten the command, or move the payload into a file the script reads."
  return 0
}

read_context() {
  local src=${BASH_SOURCE[0]} here helper ctx_err='' k i n
  local -a KV=()
  here=${src%[/\\]*}; [[ $here == "$src" ]] && here=.
  resolve_path "$PWD" "$here"; helper=$REPLY/guard_context.js
  [[ -f $helper ]] || refuse "the context helper $helper is missing" "Restore guard_context.js beside guard-bash.sh; the guard judges nothing without it."
  mapfile -d '' -t KV < <(printf '%s' "$raw" | node "$helper" 2>&1; printf '\0GUARD_EXIT\0%s\0' "${PIPESTATUS[1]}")
  declare -gA CTX=()
  n=${#KV[@]}; i=0
  # a record is KEY then VALUE; text before the first key is the helper's stderr
  while (( i < n )); do
    if [[ ${KV[i]} =~ ^(.*)(GUARD_[A-Z_]+)$ ]] && (( i + 1 < n )); then
      ctx_err+=${BASH_REMATCH[1]}; CTX[${BASH_REMATCH[2]}]=${KV[i+1]}; (( i += 2 ))
    else
      ctx_err+=${KV[i]}; (( i++ ))
    fi
  done
  [[ ${CTX[GUARD_EXIT]-} == 0 ]] || refuse "the context helper exited ${CTX[GUARD_EXIT]-?}: $ctx_err" "Fix the payload or guard_context.js; the guard judges nothing without context."
  for k in GUARD_COMMAND GUARD_AGENT_TYPE GUARD_SESSION_ID GUARD_CWD GUARD_REPO_ROOT GUARD_IS_PIPELINE GUARD_DEV_ACTIVE GUARD_HARD_DENY_HIT GUARD_OUTPUT_ROOT GUARD_SCRIPT_DIRS GUARD_SH_DIRS GUARD_PS_DIRS GUARD_PROTECTED GUARD_CRED_NAMES GUARD_POS_OUT GUARD_FILE_INPUT; do
    [[ -v CTX[$k] ]] || refuse "the context helper did not report $k $ctx_err" "Fix guard_context.js; every key of the contract must be printed."
  done
  COMMAND=${CTX[GUARD_COMMAND]}
  CMD=$COMMAND
  AGENT_TYPE=${CTX[GUARD_AGENT_TYPE]}
  IS_PIPELINE=0; [[ ${CTX[GUARD_IS_PIPELINE]} == 1 ]] && IS_PIPELINE=1
  DEV_ACTIVE=0; [[ ${CTX[GUARD_DEV_ACTIVE]} == 1 ]] && DEV_ACTIVE=1
  REPO=${CTX[GUARD_REPO_ROOT]%/}
  [[ $REPO == /* ]] || refuse "the repo root ${CTX[GUARD_REPO_ROOT]} is not a POSIX path" "Fix guard_context.js; GUARD_REPO_ROOT must be /x/... form."
  REPO_LC=${REPO,,}
  CWD=${CTX[GUARD_CWD]%/}; [[ -n $CWD ]] || CWD=$REPO
  OUTPUT_ROOT=${CTX[GUARD_OUTPUT_ROOT]}
  SCRIPT_DIRS=${CTX[GUARD_SCRIPT_DIRS]}
  PIPE_SCRIPT_DIR=${SCRIPT_DIRS%%$'\n'*}
  SH_DIRS=${CTX[GUARD_SH_DIRS]}
  PS_DIRS=${CTX[GUARD_PS_DIRS]}
  PROTECTED=${CTX[GUARD_PROTECTED]}
  CRED_NAMES=${CTX[GUARD_CRED_NAMES]}
  POS_OUT=${CTX[GUARD_POS_OUT]}
  FILE_INPUT=${CTX[GUARD_FILE_INPUT]}
  [[ -d $CWD ]] || refuse "the working directory $CWD does not exist" "Run from a directory that exists."
}

# Runs on the whole command, heredoc body included.
check_raw_text() {
  [[ -n ${CTX[GUARD_HARD_DENY_HIT]} ]] && refuse "matches the hard-deny pattern ${CTX[GUARD_HARD_DENY_HIT]}" "Do not run this; hard-deny.json beside this guard names what it stops."
  [[ $CMD == *'<<<'* ]] && refuse "here-strings are refused" "Use a quoted heredoc (<<'TAG') or pass the text as an argument."
  return 0
}

# Runs after extract_heredoc: bash does not expand a quoted heredoc body, so `$` and backticks there are text.
check_text() {
  [[ $CMD == *'$('* || $CMD == *'`'* || $CMD == *'<('* || $CMD == *'>('* ]] && refuse "command substitution is refused: the guard expands the command itself and a substitution would run code" "Run the inner command first and paste its result as a literal."
  [[ $CMD == *'$'* ]] && refuse '`$` is refused for every caller: write the literal value instead' "Replace every variable and expansion with its value."
  return 0
}

# Prints the quote state at the end of $1: 0 = outside quotes, as split_segments counts it.
quote_state() {
  local s=$1 n=${#1} i c st=0
  for ((i = 0; i < n; i++)); do
    c=${s:i:1}
    case $st in
      1) [[ $c == "'" ]] && st=0 ;;
      2) if [[ $c == '\' ]]; then st=4; elif [[ $c == '"' ]]; then st=0; fi ;;
      3) st=0 ;;
      4) st=2 ;;
      *) case $c in '\') st=3 ;; "'") st=1 ;; '"') st=2 ;; esac ;;
    esac
  done
  printf '%s' "$st"
}

extract_heredoc() {
  [[ $CMD == *'<<'* ]] || return 0
  local first rest='' tmp count tag line found=0
  local re="^(.*)<<('([A-Za-z_][A-Za-z0-9_]*)'|\"([A-Za-z_][A-Za-z0-9_]*)\")(.*)$"
  first=${CMD%%$'\n'*}
  # counted on the first line only: the body is text, and nothing but blank lines may follow the terminator
  tmp=${first//<</}; count=$(( (${#first} - ${#tmp}) / 2 ))
  [[ $CMD == *$'\n'* ]] && rest=${CMD#*$'\n'}
  (( count == 1 )) || refuse "a heredoc is permitted once and only on the first line" "Put one <<'TAG' on the first line and nothing else after the terminator."
  [[ $first =~ $re ]] || refuse "an unquoted heredoc delimiter lets bash expand the body" "Write <<'TAG' or <<\"TAG\", not <<TAG or <<-TAG."
  tag=${BASH_REMATCH[3]}${BASH_REMATCH[4]}
  CMD=${BASH_REMATCH[1]}${BASH_REMATCH[5]}
  # a << inside quotes or after a backslash is text to bash, and the lines below it are commands
  [[ $(quote_state "${BASH_REMATCH[1]}") == 0 ]] || refuse "the << is quoted or escaped, so bash would run the lines below it as commands" "Put one unquoted <<'TAG' on the first line."
  while IFS= read -r line || [[ -n $line ]]; do
    if (( found )); then
      [[ $line =~ ^[[:space:]]*$ ]] || refuse "more than one line remains outside the heredoc" "Run the extra command separately." "segment: $line"
    elif [[ $line == "$tag" ]]; then
      found=1
    fi
  done <<<"$rest"
  (( found )) || refuse "the heredoc terminator $tag was not found" "End the body with a line holding only $tag."
}

seg_end() {
  local s=$CUR
  s=${s#"${s%%[![:space:]]*}"}; s=${s%"${s##*[![:space:]]}"}
  SEGS+=("$s"); SEG_REDIR+=("$REDIR")
  [[ -n $1 ]] && JOINS+=("$1")
  CUR=''; REDIR=0
}

split_segments() {
  local s=$CMD n=${#CMD} i c nxt st=0
  SEGS=() JOINS=() SEG_REDIR=(); CUR=''; REDIR=0
  for ((i = 0; i < n; i++)); do
    c=${s:i:1}
    case $st in
      1) CUR+=$c; [[ $c == "'" ]] && st=0; continue ;;
      2) CUR+=$c; if [[ $c == '\' ]]; then st=4; elif [[ $c == '"' ]]; then st=0; fi; continue ;;
      3) CUR+=$c; st=0; continue ;;
      4) CUR+=$c; st=2; continue ;;
    esac
    nxt=${s:i+1:1}
    case $c in
      '\') st=3; CUR+=$c ;;
      "'") st=1; CUR+=$c ;;
      '"') st=2; CUR+=$c ;;
      '|') [[ $nxt == '&' ]] && refuse '`|&` is refused' "Write 2>&1 | instead."
          if [[ $nxt == '|' ]]; then seg_end '||'; ((i++)); else seg_end '|'; fi ;;
      '&') if (( i > 0 )) && [[ ${s:i-1:1} == [\<\>] ]]; then CUR+=$c
          elif [[ $nxt == '&' ]]; then seg_end '&&'; ((i++)); else seg_end '&'; fi ;;
      ';') seg_end ';' ;;
      $'\n') seg_end 'newline' ;;
      '('|')'|'#') refuse "subshells, grouping and comments are refused; run the parts as separate commands" "Remove the ( ) or # and issue each part on its own." "segment: $CUR$c" ;;
      '<'|'>') REDIR=1; CUR+=$c ;;
      *) CUR+=$c ;;
    esac
  done
  (( st == 0 )) || refuse "the command has an unbalanced quote" "Close every quote."
  seg_end ''
}

strip_redirects() {
  local s=$1
  local n=${#s} i c st=0 out='' fd sym tgt q
  RTARGETS=() WTARGETS=()
  for ((i = 0; i < n; i++)); do
    c=${s:i:1}
    case $st in
      1) out+=$c; [[ $c == "'" ]] && st=0; continue ;;
      2) out+=$c; if [[ $c == '\' ]]; then st=4; elif [[ $c == '"' ]]; then st=0; fi; continue ;;
      3) out+=$c; st=0; continue ;;
      4) out+=$c; st=2; continue ;;
    esac
    case $c in
      '\') st=3; out+=$c; continue ;;
      "'") st=1; out+=$c; continue ;;
      '"') st=2; out+=$c; continue ;;
      '<'|'>') ;;
      *) out+=$c; continue ;;
    esac
    fd=''
    if [[ $out =~ ^(.*[[:space:]])?([0-9]+)$ ]]; then fd=${BASH_REMATCH[2]}; out=${BASH_REMATCH[1]}; fi
    sym=$c
    if [[ $c == '>' && ${s:i+1:1} == '>' ]]; then sym='>>'; ((i++))
    elif [[ $c == '<' && ${s:i+1:1} == '>' ]]; then sym='<>'; ((i++)); fi
    ((i++))
    if [[ ${s:i:1} == '&' ]]; then
      tgt='&'; ((i++))
      while [[ ${s:i:1} == [0-9-] ]]; do tgt+=${s:i:1}; ((i++)); done
      [[ $tgt == '&' ]] && refuse "\`>&file\` is refused: it writes a file the guard would read as an argument" "Write > file 2>&1." "segment: $1"
    else
      while [[ ${s:i:1} == [[:space:]] ]]; do ((i++)); done
      tgt=''; q=''
      while (( i < n )); do
        c=${s:i:1}
        if [[ -n $q ]]; then if [[ $c == "$q" ]]; then q=''; else tgt+=$c; fi
        elif [[ $c == "'" || $c == '"' ]]; then q=$c
        elif [[ $c == '\' ]]; then ((i++)); tgt+=${s:i:1}
        elif [[ $c == [[:space:]] ]]; then break
        else tgt+=$c; fi
        ((i++))
      done
    fi
    ((i--))
    case "$fd$sym$tgt" in
      '2>&1'|'1>&2'|'>&2'|'</dev/null') continue ;;
    esac
    [[ $sym$tgt == '>/dev/null' ]] && continue
    (( IS_PIPELINE )) && refuse "pipeline agents may redirect only to 2>&1, >&2 or /dev/null" "Let the script write its own output under $OUTPUT_ROOT/." "segment: $1"
    (( DEV_ACTIVE )) || refuse "file redirects are refused; use the Write tool" "Write the file with the Write tool, or turn dev mode on." "segment: $1"
    # an empty target is `>|` (split off as a pipe) or a dangling operator; bash would still write a file
    [[ -n $tgt ]] || refuse "a redirect names no file" "Write > file with the file name right after it; >| is refused." "segment: $1"
    if [[ $tgt != '&'* ]]; then
      RTARGETS+=("$tgt")
      [[ $sym == '<' ]] || WTARGETS+=("$tgt")
    fi
  done
  STRIPPED=$out
}

split_words() {
  local -a all=()
  local i n sep=0
  WORDS=() NOGLOB=()
  # safe to eval here: check_text already refused $, backticks, <( and >(, so expansion cannot execute
  # the CPU limit stops a brace range such as {1..99999999} from running the guard into its timeout
  mapfile -d '' -t all < <(ulimit -t 2 2>/dev/null; cd "$CWD" 2>/dev/null || exit 3; eval "w=( $1 )" 2>/dev/null || exit 3; [ "${#w[@]}" -eq 0 ] || printf '%s\0' "${w[@]}"; printf '\037\0'; set -f; set +B; eval "v=( $1 )" 2>/dev/null || exit 3; [ "${#v[@]}" -eq 0 ] || printf '%s\0' "${v[@]}")
  wait "$!" || return 1
  n=${#all[@]}
  for ((i = 0; i < n; i++)); do
    if (( sep )); then NOGLOB+=("${all[i]}")
    elif [[ ${all[i]} == $'\037' ]]; then sep=1
    else WORDS+=("${all[i]}"); fi
  done
  (( sep ))
}

words_expanded() {
  local i
  (( ${#WORDS[@]} == ${#NOGLOB[@]} )) || return 0
  for ((i = 0; i < ${#WORDS[@]}; i++)); do [[ ${WORDS[i]} == "${NOGLOB[i]}" ]] || return 0; done
  return 1
}

is_credential_name() {
  local c
  while IFS= read -r c; do
    [[ -n $c ]] || continue
    [[ $1 == "$c" || $1 == "$c".* || $1 == "$c"-* || $1 == *"$c" ]] && return 0
  done <<<"$CRED_NAMES"
  return 1
}

word_rules() {
  local all=("${WORDS[@]}" "$@") w leaf has_find=0 i=0
  while (( i < ${#WORDS[@]} )); do
    case ${WORDS[i]} in env|time|nice|nohup|stdbuf) (( i++ )); while [[ ${WORDS[i]-} == -* ]]; do (( i++ )); done ;; *) break ;; esac
  done
  [[ ${WORDS[i]-} =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] && refuse "an environment assignment before a command is refused; run the command plainly" "Drop the NAME=value prefix; the reviewed script reads its own configuration." "word: ${WORDS[i]}"
  case ${WORDS[i]-} in
    xargs|eval|exec|source|.) refuse "a file name computed at run time cannot be judged; name the files" "List each file explicitly as an argument." "word: ${WORDS[i]}" ;;
  esac
  for w in "${all[@]}"; do
    leaf=$w
    while [[ $leaf == */ || $leaf == *\\ ]]; do leaf=${leaf%?}; done
    leaf=${leaf##*[/\\:]}; leaf=${leaf,,}
    is_credential_name "$leaf" && refuse "Credential files may not be read (guards.json credentialFileNames). The rule keys on the resolved file name, whatever command named it." "Ask for the setting by name instead of opening the file." "word: $w"
    case ${w,,} in
      find) has_find=1 ;;
      shopt) refuse "shopt is not permitted for any caller" "Spell the argument out without shell options." "word: $w" ;;
      export|declare|typeset|alias|unalias|trap|enable|hash|builtin|ulimit|umask) refuse "shell state changes are refused" "Run the command plainly; nothing may carry state across a joiner." "word: $w" ;;
      tee|dd|truncate|install|ln|attrib|icacls|del|erase|rd|md|certutil|bitsadmin|mshta|wscript|cscript|start|cmd|cmd.exe|npx|sftp|ftp|telnet) refuse "\`$w\` is not permitted for any caller" "Use the Write tool or a reviewed script under $(list_words "$SCRIPT_DIRS")." "word: $w" ;;
    esac
  done
  (( has_find )) || return 0
  for w in "${all[@]}"; do
    case $w in
      -exec|-execdir|-ok|-okdir|-delete|-fprint|-fprintf|-fls) refuse "a file name computed at run time cannot be judged; name the files" "Run find without actions, then act on the listed files." "word: $w" ;;
    esac
  done
}

require_output_target() {
  [[ -n $1 ]] || refuse "an output flag names no file" "Give the flag a path under $OUTPUT_ROOT/."
  resolve_path "$REPO" "$1"
  under "$REPLY_LC" "$REPO_LC/${OUTPUT_ROOT,,}" || refuse "a pipeline agent writes only under $OUTPUT_ROOT/" "Point the output at $OUTPUT_ROOT/." "word: $1"
}

in_list() { local x; while IFS= read -r x; do [[ -n $x && $x == "$1" ]] && return 0; done <<<"$2"; return 1; }

positional_output_index() {
  local x
  while IFS= read -r x; do
    [[ -n $x && ${x%%=*} == "$1" ]] && { printf '%s' "${x#*=}"; return 0; }
  done <<<"$POS_OUT"
  printf '0'
}

shape_A() {
  [[ ${WORDS[0]} == node || ${WORDS[0]} == python ]] || return 1
  local script=${WORDS[1]-} sp leaf i w nonflag=0 posout
  [[ -n $script ]] || refuse "node/python needs a script under $PIPE_SCRIPT_DIR/" "Name the script." "segment: ${SEGS[si]}"
  resolve_path "$REPO" "$script"; sp=$REPLY_LC
  [[ -n $PIPE_SCRIPT_DIR ]] && under "$sp" "$REPO_LC/${PIPE_SCRIPT_DIR,,}" && [[ -f $REPLY ]] && [[ $sp == *.js || $sp == *.mjs || $sp == *.cjs || $sp == *.py ]] || refuse "a pipeline agent runs only an existing .js/.mjs/.cjs/.py script under $PIPE_SCRIPT_DIR/" "Name a script that exists there." "word: $script"
  leaf=${sp##*/}
  posout=$(positional_output_index "$leaf")
  for ((i = 2; i < ${#WORDS[@]}; i++)); do
    w=${WORDS[i]}
    case ${w,,} in
      --file|--file=*)
        # scripts listed in pipelineFileFlagIsInput take --file as an INPUT spec, not an output path
        if in_list "$leaf" "$FILE_INPUT"; then [[ $w == *=* ]] || ((i++))
        elif [[ $w == *=* ]]; then require_output_target "${w#*=}"
        else ((i++)); require_output_target "${WORDS[i]-}"; fi ;;
      --out|--output|-o) ((i++)); require_output_target "${WORDS[i]-}" ;;
      --out=*|--output=*) require_output_target "${w#*=}" ;;
      -*) ;;
      *) ((nonflag++)); (( posout > 0 && nonflag == posout )) && require_output_target "$w" ;;
    esac
  done
  return 0
}

judge_pipeline() {
  local si k j nk n_seg=${#SEGS[@]} w
  KIND=()
  for ((si = 0; si < n_seg; si++)); do
    STRIPPED=${SEGS[si]}; RTARGETS=()
    (( SEG_REDIR[si] )) && strip_redirects "${SEGS[si]}"
    split_words "$STRIPPED" || refuse "the guard could not parse this segment as bash words" "Balance the quotes and avoid shell syntax." "segment: ${SEGS[si]}"
    if (( ${#WORDS[@]} == 0 )); then
      [[ -z ${SEGS[si]} ]] || refuse "the guard could not parse this segment" "Balance the quotes and avoid shell syntax." "segment: ${SEGS[si]}"
      KIND[si]=E; continue
    fi
    words_expanded && refuse "a glob or brace pattern expanded to files; spell the arguments out" "Name the exact files." "segment: ${SEGS[si]}"
    word_rules
    for w in "${WORDS[@]}"; do
      case $w in cd|pushd|popd) refuse "pipeline agents run from the repo root and may not change directory" "Give paths relative to the repo root." "word: $w" ;; esac
    done
    if shape_A; then KIND[si]=A
    elif (( ${#WORDS[@]} == 2 )) && [[ ${WORDS[0]} == echo ]]; then KIND[si]=B
    else refuse "a pipeline agent may run only \`node\`/\`python\` on a script under $PIPE_SCRIPT_DIR/, optionally fed by \`echo '<payload>' |\`, joined only by &&; nothing else" "Move the work into a reviewed script." "segment: ${SEGS[si]}"
    fi
  done
  for ((si = 0; si < n_seg; si++)); do
    k=${KIND[si]}; j=${JOINS[si]-}; nk=${KIND[si+1]-}
    [[ $k == E ]] && (( n_seg > 1 )) && refuse "an empty command segment cannot be joined" "Remove the dangling joiner." "segment: ${SEGS[si]}"
    case $j in
      '') [[ $k == B ]] && refuse "echo may only feed a script through |" "Write echo '<payload>' | node $PIPE_SCRIPT_DIR/<script>." "segment: ${SEGS[si]}" ;;
      '|') [[ $k == B && $nk == A ]] || refuse "\`|\` joins only \`echo '<payload>'\` into a node/python script" "Write echo '<payload>' | node $PIPE_SCRIPT_DIR/<script>." "segment: ${SEGS[si]}" ;;
      '&&') [[ $k == A && $nk == A ]] || refuse "\`&&\` joins only two node/python script runs" "Run the other part as its own command." "segment: ${SEGS[si]}" ;;
      *) refuse "pipeline agents may join commands only with && (or echo '<payload>' |)" "Issue the commands separately." "segment: ${SEGS[si]}" ;;
    esac
  done
  exit 0
}

check_interpreters() {
  local n=${#WORDS[@]} j k w t lt
  for ((j = 0; j < n; j++)); do
    w=${WORDS[j]}; t=${WORDS[j+1]-}; lt=${t,,}
    case ${w,,} in
      bash|sh|zsh|dash|ksh)
        for ((k = j + 1; k < n; k++)); do [[ ${WORDS[k]} == -c ]] && refuse "inline shell code is refused" "Put the code in a .sh under $(list_words "$SH_DIRS") and run that." "word: $w -c"; done
        if [[ $t == -n ]]; then (( n == j + 3 )) || refuse "\`$w -n\` takes exactly one path" "Check one script at a time." "segment: ${SEGS[si]}"
        elif [[ $lt == *.sh ]]; then
          resolve_path "$CWD" "$t" && under_dirs "$REPLY_LC" "$SH_DIRS" || refuse "a shell script runs only from $(list_words "$SH_DIRS")" "Move the script into a reviewed directory." "word: $t"
        else refuse "\`$w\` runs only \`-n <path>\` or a .sh script from a reviewed directory" "Put the code in a .sh under $(list_words "$SH_DIRS")." "segment: ${SEGS[si]}"
        fi ;;
      powershell|pwsh|powershell.exe|pwsh.exe)
        if (( n == j + 2 )) && [[ $lt == -version || $lt == -help || $lt == '-?' || $lt == '/?' ]]; then continue; fi
        # with no -File, powershell runs whatever arrives on stdin (echo '...' | pwsh, or a heredoc body)
        (( n > j + 1 )) || refuse "powershell runs only a -File script from a reviewed directory; it would run its stdin as code" "Put the code in a .ps1 under a reviewed directory and run it with -File." "word: $w"
        for ((k = j + 1; k < n; k++)); do
          case ${WORDS[k],,} in
            -noprofile|-nologo|-noninteractive|-executionpolicy|bypass) ;;
            -file)
              t=${WORDS[k+1]-}
              resolve_path "$CWD" "$t" && under_dirs "$REPLY_LC" "$PS_DIRS" || refuse "powershell -File runs only a script from $(list_words "$PS_DIRS")" "Move the script into a reviewed directory." "word: $t"
              break ;;
            *) refuse "powershell runs only a -File script from a reviewed directory; inline code is refused" "Put the code in a .ps1 under a reviewed directory and run it with -File." "word: ${WORDS[k]}" ;;
          esac
        done ;;
      python|python3|py|python.exe|node|node.exe|perl|ruby)
        [[ $t == --version || $t == -V || $t == -v ]] && continue
        [[ -n $t && $t != -* ]] && [[ $lt == *.py || $lt == *.js || $lt == *.mjs || $lt == *.cjs || $lt == *.pl || $lt == *.rb ]] && resolve_path "$CWD" "$t" && under_dirs "$REPLY_LC" "$SCRIPT_DIRS" || refuse "inline interpreter code and scripts outside the reviewed directories are refused" "Run a script under $(list_words "$SCRIPT_DIRS")." "word: $w ${t}" ;;
    esac
  done
}

check_git() {
  local n=${#WORDS[@]} g=-1 k w nx
  if [[ ${WORDS[0]} == git ]]; then g=0
  elif [[ ${WORDS[0]} == time || ${WORDS[0]} == env || ${WORDS[0]} == nice ]] && [[ ${WORDS[1]-} == git ]]; then g=1
  else return 0; fi
  for ((k = g + 1; k < n; k++)); do
    w=${WORDS[k]}; nx=${WORDS[k+1]-}
    [[ $w == -c ]] && refuse "git -c is refused: a command-line config can define an alias or a pager that runs a program" "Run git without -c." "word: $w"
    [[ $w == alias.* || $w == *'=!'* ]] && refuse "a git alias defined on the command line runs a program" "Run the git subcommand directly." "word: $w"
    case $w in
      config) [[ $nx == --get || $nx == --list || $nx == -l ]] || refuse "git config may only be read" "Use git config --get or --list." "word: $w $nx" ;;
      submodule|filter-branch|daemon|instaweb|credential) refuse "git $w is refused" "This subcommand reaches outside the checkout; do not run it." "word: $w" ;;
      remote) [[ $nx == add || $nx == set-url ]] && refuse "git remote $nx is refused" "Remotes are changed by a human." "word: $w $nx" ;;
    esac
    if [[ -z $AGENT_TYPE ]]; then
      if (( DEV_ACTIVE == 0 )) && [[ $w == add || $w == commit ]]; then refuse "git add/commit needs dev mode on; a commit is a deliberate maintenance act" "Turn dev mode on (/dev) and commit through a message file." "word: $w"; fi
      continue
    fi
    case $w in
      add|commit|stash|tag|restore|switch|rm|mv) refuse "a subagent does not commit; the orchestrator does" "Return the change as text; the orchestrator commits." "word: $w" ;;
      branch) [[ $nx == -d || $nx == -D ]] && refuse "a subagent does not commit; the orchestrator does" "Return the change as text; the orchestrator commits." "word: $w $nx" ;;
    esac
  done
}

is_protected() {
  local d
  while IFS= read -r d; do
    [[ -n $d ]] || continue
    { [[ $1 == "$REPO_LC/${d,,}" ]] || under "$1" "$REPO_LC/${d,,}"; } && return 0
  done <<<"$PROTECTED"
  return 1
}

check_containment() {
  local n=${#WORDS[@]} j k w p
  for ((j = 0; j < n; j++)); do
    case ${WORDS[j]} in rm|rmdir|mv|cp|mkdir|touch) ;; *) continue ;; esac
    for ((k = j + 1; k < n; k++)); do
      w=${WORDS[k]}; [[ $w == -* ]] && continue
      resolve_path "$CWD" "$w"; p=$REPLY_LC
      { [[ $p == "$REPO_LC" ]] || is_protected "$p"; } && refuse "the guard does not delete or move the project root or its own enforcement" "Leave the project root and $(list_words "$PROTECTED") alone." "word: $w"
      under "$p" "$REPO_LC" || refuse "${WORDS[j]} may touch only paths inside the repository" "Name a path under the repo root." "word: $w"
    done
    return 0
  done
}

# Dev mode lets the orchestrator redirect into files; like the Write tool in dev mode, only inside the project.
check_redirect_targets() {
  local t p
  for t in "${WTARGETS[@]}"; do
    [[ $t == /dev/null ]] && continue
    [[ $t == *[*?[]* ]] && refuse "a redirect target may not be a glob" "Name the exact file." "target: $t"
    resolve_path "$CWD" "$t"; p=$REPLY_LC
    { [[ $p == "$REPO_LC" ]] || is_protected "$p"; } && refuse "a redirect may not write the project root or the guard's own enforcement" "Leave $(list_words "$PROTECTED") alone." "target: $t"
    under "$p" "$REPO_LC" || refuse "a redirect writes only inside the repository, even in dev mode" "Name a path under the repo root." "target: $t"
  done
}

judge_orchestrator() {
  local si n_seg=${#SEGS[@]}
  for ((si = 0; si < n_seg; si++)); do
    STRIPPED=${SEGS[si]}; RTARGETS=() WTARGETS=()
    (( SEG_REDIR[si] )) && strip_redirects "${SEGS[si]}"
    check_redirect_targets
    split_words "$STRIPPED" || refuse "the guard could not parse this segment as bash words" "Balance the quotes and avoid shell syntax." "segment: ${SEGS[si]}"
    if (( ${#WORDS[@]} == 0 )); then
      [[ -z ${SEGS[si]} ]] || refuse "the guard could not parse this segment" "Balance the quotes and avoid shell syntax." "segment: ${SEGS[si]}"
      continue
    fi
    word_rules "${RTARGETS[@]}"
    check_interpreters
    check_git
    check_containment
  done
  exit 0
}

read_payload
read_context
check_raw_text
extract_heredoc
check_text
(( ${#CMD} > LINE_CEILING )) && refuse "the command line exceeds $LINE_CEILING characters; the guard walks it character by character, so put the payload in a quoted heredoc or in a script" "Move the payload into a heredoc body or a reviewed script."
split_segments
if (( IS_PIPELINE )); then judge_pipeline; else judge_orchestrator; fi
