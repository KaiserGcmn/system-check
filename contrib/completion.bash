# bash completion for system-check
_system_check() {
	local cur=${COMP_WORDS[COMP_CWORD]} state=${XDG_STATE_HOME:-$HOME/.local/state}/system-check
	COMPREPLY=()
	if [ "$COMP_CWORD" = 1 ]; then
		mapfile -t COMPREPLY < <(compgen -W '-v --json --now --root --watch --help --version list known baseline solved forget' -- "$cur")
		return
	fi
	# IDs contain a colon, which readline takes for the end of a word
	local ids=''
	case ${COMP_WORDS[1]} in
	known | solved) ids=$(grep -oE '"(kernel|log):[^" ]+"' "$state/state.json" 2>/dev/null) ;;
	forget) ids=$(grep -ohE '"(kernel|log):[^" ]+"' "$state/known.json" "$state/solved.json" 2>/dev/null) ;;
	esac
	cur=${COMP_LINE:0:COMP_POINT}
	cur=${cur##* }
	mapfile -t COMPREPLY < <(compgen -W "${ids//\"/}" -- "$cur")
	case $cur in *:*) COMPREPLY=("${COMPREPLY[@]#"${cur%"${cur##*:}"}"}") ;; esac
}
complete -F _system_check system-check
