#!/bin/bash
# Watch a file, re-rendering every N seconds. j/k or arrows scroll (prefix a count, e.g. 10j), g/G top/bottom, q quits.
# Usage: ./swatch.sh 30 /path/to/file.txt
#
#
INTERVAL=${1:-30}
FILE=$2
COUNT=""
HEADER_SIZE=4
MOVE=0
MULTIPLIER=1

# hide cursor
tput civis
trap "tput cnorm; exit" INT TERM EXIT

if [ -z "$FILE" ]; then
	echo "Usage: $0 [interval_seconds] <filename>"
	exit 1
fi

LINES=$(tput lines)
START_LINE=$(($HEADER_SIZE + 1))

while true; do
	clear

	# Display header
	echo "----------------------------------------"
	echo "--- $FILE (Updating every $INTERVAL s) -Line $START_LINE ==="
	echo "Controls: j/k to scroll, Ctrl+C to exit"
	echo "----------------------------------------"


	# Display chunk of file
	tail -n +$START_LINE "$FILE" | head -n $((LINES - 4))

	# Wait for input or timeout
	read -t $INTERVAL -s -n 1 key

	# handle count input
	if [[ "$key" =~ ^[0-9]$ ]]; then
		COUNT="${COUNT}${key}"
		continue
	fi


	# determine multiplier
	if [ -n "$COUNT" ]; then
		MULTIPLIER=$COUNT
		COUNT=""
	fi


	# Hnadle excape seq and normal keys
	if [[ "$key" == $'\x1b' ]]; then
		read -s -n 2 -t 0.01 seq
		if [[ "$seq" == "[A" ]]; then # up arrow
			((START_LINE -= MULTIPLIER))
			((START_LINE < (HEADER_SIZE + 1))) && START_LINE=1
			MOVE=1
		elif [[ "$seq" == "[B" ]]; then # down arrow
			((START_LINE++))
			MOVE=1
		fi
	elif [[ "$key" == "k" || "$key" == "K" ]]; then
		((START_LINE -= MULTIPLIER))
		((START_LINE < (HEADER_SIZE + 1))) && START_LINE=1
		MOVE=1
	elif [[ "$key" == "j" || "$key" == "J" ]]; then # down arrow
		((START_LINE += MULTIPLIER))
		MOVE=1
	elif [[ "$key" == "q" || "$key" == "Q" ]]; then
		break
	elif [[ "$key" == "g" || "$key" == "G" ]]; then
		if [[ "$key" == "g" ]]; then START_LINE=1; else START_LINE=999999; fi
		MOVE=1
	fi



	((START_LINE < (HEADER_SIZE + 1))) && START_LINE=$((HEADER_SIZE + 1))

	#reset count
	if [[ $MOVE -eq 1 ]]; then
		COUNT=""
		MOVE=0
	fi

	if [[ -n "$key" && $MOVE -eq 0 && ! "$key" =~ ^[0-9]$ ]]; then
		COUNT=""
	fi
done

tput cnorm
