#!/bin/sh
case "$1" in
  *Username*) printf '%s\n' 'x-access-token' ;;
  *Password*) exec "$REPOGLINT_PYTHON" "$REPOGLINT_HELPER" ;;
  *) exit 1 ;;
esac
