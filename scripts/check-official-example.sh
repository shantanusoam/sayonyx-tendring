#!/bin/sh
# Explicit on-demand verification of a historical public amendment.
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl --fail --location --max-time 45 --silent --show-error \
  https://www.iitk.ac.in/data/tender/file/extend-GeM-Bid-Finalization-6703910-30-09-25.pdf \
  -o "$work/extension.pdf"
pdftotext -layout "$work/extension.pdf" "$work/extension.txt"
python3 -m engine extension "$work/extension.txt"
