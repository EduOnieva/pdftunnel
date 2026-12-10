#!/usr/bin/env bash
# Reads the message of a Dependabot commit and says whether every update in it is a patch
# (1.2.3 -> 1.2.4). Exit 0: all of them are. Exit 1: one is not, or the message does not
# say. Dependabot ends its commit message with a list, one entry per package:
#
#   updated-dependencies:
#   - dependency-name: pyyaml
#     update-type: version-update:semver-patch
#
# The workflow "Security updates" merges by itself only what passes here. Whatever is unclear
# is a "no": a person looks at it.
set -euo pipefail

message="$(cat)"
names="$(grep -cE '^- dependency-name: ' <<<"$message" || true)"
types="$(grep -E '^  update-type: ' <<<"$message" || true)"

if [ "$names" -eq 0 ]; then
  echo "not a patch update: the message names no package" >&2
  exit 1
fi
if [ "$(grep -c . <<<"$types" || true)" -ne "$names" ]; then
  echo "not a patch update: $names package(s), and not each one says what kind of update it is" >&2
  exit 1
fi
other="$(grep -vE '^  update-type: version-update:semver-patch$' <<<"$types" || true)"
if [ -n "$other" ]; then
  echo "not a patch update: $(tr -s ' \n' ' ' <<<"$other")" >&2
  exit 1
fi
echo "$names package(s), every one a patch update"
