#!/bin/sh
# Starts Book Upload Helper. Leave the window open while you use it.
cd "$(dirname "$0")" || exit 1
if python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    python3 "Book Upload Helper.py" "$@"
else
    echo "Book Upload Helper needs Python 3.10 or newer. Install \"python3\" with your Linux's own app store or software tool, then start this again."
fi
if [ -t 0 ]; then
    printf '\nPress Enter to close this window. '
    read -r _
fi
