#!/bin/bash
# Watch a file, re-rendering every N seconds. j/k or arrows scroll (prefix a count, e.g. 10j), g/G top/bottom, q quits.
# Usage: ./swatch.sh 30 /path/to/file.txt
#
# TOP is a FILE line (1 = the first line shown); HEADER_ROWS is SCREEN rows. They are kept apart.

HEADER_ROWS=4
TOP=1
COUNT=""
BODY_ROWS=1

# The TOP that shows the last page of the file.
last_top() {
	local total t
	total=$(awk 'END { print NR }' "$FILE" 2>/dev/null)
	t=$(( ${total:-0} - BODY_ROWS + 1 ))
	(( t < 1 )) && t=1
	echo "$t"
}

# Apply one key (and the rest of an escape sequence) to TOP and COUNT. Returns 1 to quit.
handle_key() {
	local key=$1 seq=$2 n max
	[[ -z "$key" ]] && return 0                    # timeout: refresh, keep a half-typed count
	if [[ "$key" =~ ^[0-9]$ ]]; then
		COUNT="${COUNT}${key}"
		return 0
	fi
	n=$(( 10#${COUNT:-1} ))
	(( n < 1 )) && n=1
	COUNT=""                                       # a count applies to one motion only
	case "$key$seq" in
		k|K|$'\x1b[A') TOP=$(( TOP - n )) ;;
		j|J|$'\x1b[B') TOP=$(( TOP + n )) ;;
		g) TOP=1 ;;
		G) TOP=$(last_top) ;;
		q|Q) return 1 ;;
	esac
	max=$(last_top)
	(( TOP > max )) && TOP=$max
	(( TOP < 1 )) && TOP=1
	return 0
}

render() {
	clear
	echo "----------------------------------------"
	echo "--- $FILE (updating every $INTERVAL s) - line $TOP ---"
	echo "Controls: [count]j/k or arrows scroll, g/G top/bottom, q quits"
	echo "----------------------------------------"
	tail -n +"$TOP" "$FILE" | head -n "$BODY_ROWS"
}

main() {
	INTERVAL=${1:-30}
	FILE=$2
	if [ -z "$FILE" ]; then
		echo "Usage: $0 [interval_seconds] <filename>"
		exit 1
	fi

	tput civis                                     # hide cursor
	trap "tput cnorm; exit" INT TERM EXIT

	local key seq
	while true; do
		BODY_ROWS=$(( $(tput lines) - HEADER_ROWS ))
		(( BODY_ROWS < 1 )) && BODY_ROWS=1
		render
		key=""
		seq=""
		read -t "$INTERVAL" -s -n 1 key
		[[ "$key" == $'\x1b' ]] && read -s -n 2 -t 0.01 seq
		handle_key "$key" "$seq" || break
	done
}

# Sourcing the file (as the tests do) defines the functions without starting the loop.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
	main "$@"
fi
