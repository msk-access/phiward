#!/bin/sh
# phiward's one-line installer. In a terminal (bash, zsh or sh):
#
#   sh -c "$(curl -fsSL https://raw.githubusercontent.com/msk-access/phiward/v0.2.0b3/install.sh)"
#
# It downloads uv's release archive, checks it against the sha256 pinned below, installs
# phiward with that uv, and starts `phiward setup`. It shows what it will do and asks once
# first; nothing is written before that yes. The body is in functions, and only the last line
# runs anything, inside braces: a download cut short runs nothing, and with `curl ... | sh` the
# shell exits after main instead of reading more commands. docs/releasing.md bumps the versions.

PHIWARD_VERSION=0.2.0b3
UV_VERSION=0.13.12

# sha256 of uv's release archive per platform (from the release's .sha256 files).
uv_sha256() {
    case $1 in
        aarch64-apple-darwin) echo d905e1a64548255c3ed1235fc933e5f7d0d5b7351d2b458c715d47577fe1412c ;;
        x86_64-apple-darwin) echo ed4e96c5b2c69dc1d3f0866ad5e3b659eeb6bd3e0f2dcf60b7c7d8fa39e77e72 ;;
        x86_64-unknown-linux-gnu) echo 0bc2e0afabc7791518b20545e54bc5dec8c401b4063ce4b5060133a73210f8ee ;;
        aarch64-unknown-linux-gnu) echo 33566e9a9736a658745e843cae59e9d749c46b370ec1a96394a1bbae4cfc64bc ;;
        *) return 1 ;;
    esac
}

say() {
    printf '%s\n' "$*"
}

die() {
    printf 'phiward installer: %s\n' "$*" >&2
    exit 1
}

uv_target() {
    case $(uname -m) in
        arm64 | aarch64) _pw_arch=aarch64 ;;
        x86_64 | amd64) _pw_arch=x86_64 ;;
        *) return 1 ;;
    esac
    case $(uname -s) in
        Darwin) echo "$_pw_arch-apple-darwin" ;;
        Linux) echo "$_pw_arch-unknown-linux-gnu" ;;
        *) return 1 ;;
    esac
}

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        set -- $(sha256sum "$1")
    elif command -v shasum >/dev/null 2>&1; then
        set -- $(shasum -a 256 "$1")
    else
        return 1
    fi
    echo "$1"
}

fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL -o "$2" "$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O "$2" "$1"
    else
        say "neither curl nor wget is on PATH" >&2
        return 1
    fi
}

put() {
    # Copy $1 to $2 through a new file in the same folder (made by mktemp, so no name planted
    # there is written through), so $2 is never half written.
    _pw_new=$(mktemp "$2.XXXXXX") || return 1
    if cp "$1" "$_pw_new" && chmod 755 "$_pw_new" && mv -f "$_pw_new" "$2"; then
        return 0
    fi
    rm -f "$_pw_new"
    return 1
}

bin_is_safe() {
    # phiward's launcher goes into $1 and the PATH will name it. Walk $1 from / as the system
    # resolves it, link by link. Each folder on the way must be yours or root's, and writable
    # by others only with the sticky bit (as /tmp is); each link must be yours or root's (it
    # sits in a folder that passed). $1 itself, when it exists, must be a folder of yours that
    # no one else can write. find must name what passes, so a find that fails refuses. With
    # $2 = made (once made), every part must exist: then no one else can swap one. A part that
    # is not yours or root's, or that others can write, is noted (note_bad) and the walk goes
    # on, so refuse_bin names them all; any other fault stops it at once, with _pw_bad the part
    # that failed and _pw_why what was wrong with it.
    _pw_why=check
    _pw_uid=$(id -u) || return 1
    _pw_cur=/
    _pw_todo=$1
    _pw_hops=0
    _pw_why=owner
    _pw_bad=/
    _pw_nbad=0
    _pw_list=
    _pw_fix=
    _pw_other=
    _pw_unk=
    _pw_seen="
"
    above_ok / || note_bad / || return 1
    while :; do
        while :; do
            case $_pw_todo in
                /*) _pw_todo=${_pw_todo#/} ;;
                *) break ;;
            esac
        done
        [ -n "$_pw_todo" ] || break
        case $_pw_todo in
            */*) _pw_c=${_pw_todo%%/*}; _pw_todo=${_pw_todo#*/} ;;
            *) _pw_c=$_pw_todo; _pw_todo= ;;
        esac
        _pw_n=${_pw_cur%/}/$_pw_c
        _pw_bad=$_pw_n
        case $_pw_c in
            .) continue ;;
            ..) _pw_cur=${_pw_cur%/*}; [ -n "$_pw_cur" ] || _pw_cur=/; continue ;;
            *"
"*) _pw_why=newline; return 1 ;;  # a command substitution would drop a trailing one
        esac
        if [ -L "$_pw_n" ]; then
            _pw_hops=$((_pw_hops + 1))
            [ "$_pw_hops" -le 40 ] || { _pw_why=loop; return 1; }
            _pw_ok=$(find "$_pw_n" -prune -type l \( -user "$_pw_uid" -o -user 0 \) \
                -exec printf '%s/' {} \;) || _pw_ok=
            [ "$_pw_ok" = "$_pw_n/" ] || note_bad "$_pw_n" || return 1
            if [ "${_pw_rl-}" = yes ]; then
                # this readlink prints the whole target and one line break (busybox, GNU): an
                # x after it keeps a trailing one (busybox's find has no -lname)
                _pw_t=$(readlink "$_pw_n" && printf x) || { _pw_why=link; return 1; }
                case $_pw_t in
                    *"
x") _pw_t=${_pw_t%"
x"} ;;
                    *) _pw_why=link; return 1 ;;
                esac
                case $_pw_t in *"
"*) _pw_why=newline; return 1 ;; esac
            else
                # find must say the target has no line break: readlink's would be cut short
                _pw_ok=$(find "$_pw_n" -prune ! -lname '*
*' -exec printf '%s/' {} \;) || _pw_ok=
                [ "$_pw_ok" = "$_pw_n/" ] || { _pw_why=newline; return 1; }
                _pw_t=$(readlink "$_pw_n") || { _pw_why=link; return 1; }
            fi
            [ -n "$_pw_t" ] || { _pw_why=link; return 1; }
            case $_pw_t in /*) _pw_cur=/ ;; esac
            _pw_todo=$_pw_t${_pw_todo:+/$_pw_todo}
        elif [ -d "$_pw_n" ]; then
            above_ok "$_pw_n" || note_bad "$_pw_n" || return 1
            _pw_cur=$_pw_n
        elif [ -e "$_pw_n" ]; then
            _pw_why=notdir
            return 1
        else
            # Before mkdir the rest may be missing (mkdir makes it, yours); after, never. The
            # walk goes on, so every name after it is read before anything is made.
            _pw_why=missing
            [ "$2" != made ] || return 1
            _pw_why=owner
            _pw_cur=$_pw_n
        fi
    done
    _pw_bad=$_pw_cur
    if ! [ -e "$_pw_cur" ] && ! [ -L "$_pw_cur" ]; then
        [ "$_pw_nbad" -eq 0 ]
        return
    fi
    _pw_ok=$(find "$_pw_cur" -prune -type d -user "$_pw_uid" ! -perm -020 ! -perm -002 \
        -exec printf '%s/' {} \;) || _pw_ok=
    [ "$_pw_ok" = "$_pw_cur/" ] || note_bad "$_pw_cur" || return 1
    [ "$_pw_nbad" -eq 0 ]
}

note_bad() {
    # $1 is not yours alone: note whose it is, for refuse_bin. Returns 1 when that cannot be
    # checked (find failed): then nothing else on the way can be judged either.
    case $_pw_seen in
        *"
$1
"*) return 0 ;;  # named already (a link led back to it)
    esac
    _pw_seen="$_pw_seen$1
"
    _pw_nbad=$((_pw_nbad + 1))
    [ "$_pw_nbad" -gt 1 ] || _pw_first=$1
    if _pw_mine=$(find "$1" -prune -user "$_pw_uid" -exec printf '%s/' {} \; 2>/dev/null) &&
        [ "$_pw_mine" = "$1/" ]; then
        _pw_kind=mine
        _pw_fix="$_pw_fix $(shell_word "$1")"
        _pw_list="$_pw_list
$1 (yours)"
    elif [ -n "$_pw_mine" ] || ! { [ -e "$1" ] || [ -L "$1" ]; } ||
        ! find "$1" -prune >/dev/null 2>&1; then
        _pw_kind=unknown
        _pw_unk=yes
        _pw_list="$_pw_list
$1 (whose it is could not be checked: find failed)"
        return 1
    else
        _pw_kind=other
        _pw_other=yes
        _pw_list="$_pw_list
$1 (another account's)"
    fi
}

readlink_shows_all() {
    # Whether readlink prints a link's whole target, a trailing line break too, as busybox's
    # and GNU's do: then bin_is_safe reads it. macOS's hides that line break; there (and if this
    # check fails) find's -lname says whether a target has one, as before.
    ln -s "t
" "$_pw_tmp/rl" 2>/dev/null && [ "$(readlink "$_pw_tmp/rl" && printf x)" = "t

x" ]
}

above_ok() {
    # (find prints the path with a / after it: the walk refuses names with a line break)
    _pw_ok=$(find "$1" -prune -type d \( -user "$_pw_uid" -o -user 0 \) \
        \( \( ! -perm -020 ! -perm -002 \) -o -perm -1000 \) -exec printf '%s/' {} \;) ||
        return 1
    [ "$_pw_ok" = "$1/" ]
}

shell_word() {
    # $1 as one word for a shell: as it is when it needs no quotes, else in single quotes.
    # (an x after it keeps a trailing newline, which a command substitution would drop)
    case $1 in
        *[!A-Za-z0-9_./+:@-]*)
            _pw_q=$(printf '%sx' "$1" | sed "s/'/'\\\\''/g")
            printf "'%s'" "${_pw_q%x}" ;;
        *) printf '%s' "$1" ;;
    esac
}

refuse_bin() {
    # The refusal for bin_is_safe's _pw_bad, with a step that works for it.
    case $_pw_why in
        loop) die "$_pw_bad: too many links on the way to uv's bin folder: refused. Remove the loop, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others)." ;;
        link) die "$_pw_bad is a link that cannot be read: refused. Remove it, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others)." ;;
        newline) die "$_pw_bad has a line break in its name or its link's target (or that could not be checked): refused. Rename it, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others)." ;;
        notdir) die "$_pw_bad is on the way to uv's bin folder but is not a folder: refused. Move it, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others)." ;;
        missing) die "$_pw_bad is missing after mkdir made it: refused. Run the line again." ;;
        check) die "the folders on the way to uv's bin folder could not be checked (\`id -u\` failed): refused. Check that \`id -u\` works, then run the line again." ;;
    esac
    # The parts note_bad noted: one is said as before; several are listed, with one step each.
    _pw_other_step="run the line with your account's own home folder as HOME, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others), or ask the admins to remove group and other write on"
    if [ "$_pw_nbad" -eq 1 ]; then
        _pw_pre="$_pw_first is not yours alone (another owner, or writable by others): refused."
        case $_pw_kind in
            mine) die "$_pw_pre Fix: \`chmod go-w $(shell_word "$_pw_first")\`, then run the line again." ;;
            unknown) die "$_pw_pre Whose it is could not be checked (find failed). Check that \`find\` works here (\`command -v find\`), then run the line again." ;;
        esac
        die "$_pw_pre It belongs to another account, so chmod cannot fix it: $_pw_other_step $_pw_first."
    fi
    _pw_msg="$_pw_nbad folders on the way to uv's bin folder are not yours alone (another owner, or writable by others): refused.$_pw_list"
    [ -z "$_pw_fix" ] || _pw_msg="$_pw_msg
Fix yours: \`chmod go-w$_pw_fix\`."
    [ -z "$_pw_other" ] || _pw_msg="$_pw_msg
chmod cannot fix another account's: $_pw_other_step them."
    [ -z "$_pw_unk" ] || _pw_msg="$_pw_msg
Check that \`find\` works here (\`command -v find\`)."
    die "$_pw_msg
Then run the line again."
}

main() {
    # New files writable by you alone; a stricter umask stays as it is.
    umask "$(printf '%o' $((0$(umask) | 022)))"
    [ $# -eq 0 ] || die "it takes no arguments."
    _pw_steps="https://github.com/msk-access/phiward/blob/v$PHIWARD_VERSION/docs/quickstart.md"

    _pw_target=$(uv_target) || die "no uv build for $(uname -s) $(uname -m); install step by step: $_pw_steps"
    command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 ||
        die "it needs sha256sum or shasum to check what it downloads, and neither is on PATH."
    if [ ! -t 0 ]; then
        # `curl ... | sh` gives the script as stdin; the questions need the terminal.
        if (exec </dev/tty) 2>/dev/null; then
            exec </dev/tty
        else
            die "it asks before it writes, and needs a terminal. Run the line in a terminal."
        fi
    fi

    _pw_tmp=
    trap '[ -z "$_pw_tmp" ] || rm -rf "$_pw_tmp"' EXIT
    trap 'exit 1' HUP INT TERM
    _pw_tmp=$(mktemp -d "${TMPDIR:-/tmp}/phiward-install.XXXXXX") || die "cannot make a temporary folder."

    _pw_url="${PHIWARD_UV_BASE:-https://github.com/astral-sh/uv/releases/download}/$UV_VERSION/uv-$_pw_target.tar.gz"
    say "Downloading uv $UV_VERSION ($_pw_target) to check it; nothing is installed yet."
    fetch "$_pw_url" "$_pw_tmp/uv.tar.gz" || die "could not download $_pw_url"
    _pw_got=$(sha256_of "$_pw_tmp/uv.tar.gz")
    _pw_want=$(uv_sha256 "$_pw_target")
    [ -n "$_pw_got" ] && [ "$_pw_got" = "$_pw_want" ] ||
        die "the download's sha256 is not the one pinned for uv $UV_VERSION: refused. Got $_pw_got."
    mkdir "$_pw_tmp/uv" && tar -xzf "$_pw_tmp/uv.tar.gz" -C "$_pw_tmp/uv" ||
        die "cannot unpack the uv archive."
    _pw_uv="$_pw_tmp/uv/uv-$_pw_target/uv"
    [ -x "$_pw_uv" ] && [ -x "$_pw_uv"x ] || die "the uv archive does not hold uv and uvx."
    "$_pw_uv" --version >/dev/null 2>&1 ||
        die "uv cannot run from ${TMPDIR:-/tmp} (mounted noexec?). Run the line again with TMPDIR set to a folder of your own: mkdir -p ~/tmp && TMPDIR=~/tmp sh -c ..."

    _pw_bin=$("$_pw_uv" tool dir --bin) || die "uv cannot name its bin folder."
    case $_pw_bin in
        /*) ;;
        *) die "uv's bin folder is not an absolute path: $_pw_bin" ;;
    esac
    _pw_rl=no
    if readlink_shows_all; then _pw_rl=yes; fi
    bin_is_safe "$_pw_bin" || refuse_bin
    case ":$PATH:" in
        *":$_pw_bin:"*) _pw_on_path=yes ;;
        *) _pw_on_path=no ;;
    esac
    case $_pw_bin in
        "$HOME"/*) _pw_show="~${_pw_bin#"$HOME"}" ;;
        *) _pw_show=$_pw_bin ;;
    esac
    _pw_new=
    for _pw_name in uv uvx; do
        [ -e "$_pw_bin/$_pw_name" ] || [ -L "$_pw_bin/$_pw_name" ] || _pw_new="$_pw_new $_pw_name"
    done

    say ""
    say "This installs phiward $PHIWARD_VERSION:"
    if [ -n "$_pw_new" ]; then
        say "  - uv $UV_VERSION (sha256 checked) into $_pw_show:$_pw_new."
    fi
    if [ "$_pw_new" != " uv uvx" ]; then
        say "    What you have in $_pw_show already stays as it is."
    fi
    say "  - phiward $PHIWARD_VERSION into $_pw_show, with a Python of its own that uv downloads:"
    say "    uv tool install --python-preference only-managed phiward==$PHIWARD_VERSION"
    if [ "$_pw_on_path" = no ]; then
        say "  - $_pw_show is not on your PATH: \`uv tool update-shell\` adds it in your"
        say "    shell's start file."
    fi
    say "  - then \`phiward setup\` starts in your home folder; it asks before each change."
    say "New files and folders are writable by you alone (umask 022)."
    printf 'Go on? [y/N] '
    read -r _pw_answer || _pw_answer=
    case $_pw_answer in
        y | Y | yes | Yes | YES) ;;
        *)
            say ""
            say "Nothing installed. To install step by step: $_pw_steps"
            exit 1
            ;;
    esac

    # The install runs the uv that was checked, in the temporary folder, never the copy.
    # Make the missing folders one at a time, the top one first, and check each before the
    # next: a plain mkdir does not follow a link that someone puts in the way.
    until [ -e "$_pw_bin" ] || [ -L "$_pw_bin" ]; do
        _pw_d=$_pw_bin
        while :; do
            _pw_up=${_pw_d%/*}
            [ -n "$_pw_up" ] || _pw_up=/
            if [ -e "$_pw_up" ] || [ -L "$_pw_up" ]; then break; fi
            _pw_d=$_pw_up
        done
        mkdir "$_pw_d" 2>/dev/null || [ -e "$_pw_d" ] || [ -L "$_pw_d" ] ||
            die "cannot make $_pw_d (no right to write in the folder above it?): refused. Run the line with your account's own home folder as HOME, or set UV_TOOL_BIN_DIR to a folder of yours (its folders yours or root's, and not writable by others)."
        bin_is_safe "$_pw_d" made || refuse_bin
    done
    bin_is_safe "$_pw_bin" made || refuse_bin
    for _pw_name in $_pw_new; do
        put "$_pw_tmp/uv/uv-$_pw_target/$_pw_name" "$_pw_bin/$_pw_name" ||
            die "cannot write $_pw_name into $_pw_bin."
        say "$_pw_name $UV_VERSION is in $_pw_show."
    done
    UV_NO_MODIFY_PATH=1 "$_pw_uv" tool install --python-preference only-managed \
        "phiward==$PHIWARD_VERSION" || die "uv could not install phiward $PHIWARD_VERSION."
    if [ "$_pw_on_path" = no ]; then
        "$_pw_uv" tool update-shell || {
            _pw_on_path=failed
            say "Could not add $_pw_bin to PATH; add it to your shell's start file yourself."
        }
    fi
    [ -x "$_pw_bin/phiward" ] || die "phiward is not in $_pw_bin after the install."

    _pw_rc=0
    # cd in subshells: the EXIT trap removes $_pw_tmp, which may be relative to this folder
    if (cd "$HOME") 2>/dev/null; then
        say ""
        say "Starting $_pw_bin/phiward setup"
        (cd "$HOME" && exec "$_pw_bin/phiward" setup) || _pw_rc=$?
        _pw_end="setup did not finish (exit status $_pw_rc); its last lines above say why and what to do next."
    else
        _pw_rc=1
        _pw_end="setup did not start: the installer cannot change to your home folder ($HOME). Next: check that HOME names your home folder, then run \`(cd ~ && phiward setup)\`."
    fi
    if [ "$_pw_rc" -ne 0 ]; then
        # setup's own last lines name its step; the install itself is done
        say ""
        say "phiward $PHIWARD_VERSION is installed in $_pw_show. $_pw_end"
        [ "$_pw_on_path" != no ] ||
            say "Open a new terminal first, so that your shell finds phiward."
    fi
    # setup's lines came after update-shell's failure: say its step again, last
    [ "$_pw_on_path" != failed ] ||
        say "Add $_pw_show to PATH in your shell's start file, then open a new terminal, so that your shell finds phiward."
    return "$_pw_rc"
}

{ main "$@"; exit; }
