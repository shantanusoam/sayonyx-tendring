#!/bin/sh
# Explicit on-demand verification of historical public notice, extension, and cancellation pairs.
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl --fail --location --max-time 45 --silent --show-error \
  https://www.iitk.ac.in/data/tender/file/GeM-Bidding-8374247-19-09-25.pdf \
  -o "$work/notice.pdf"
curl --fail --location --max-time 45 --silent --show-error \
  https://www.iitk.ac.in/data/tender/file/extend-GeM-Bid-Finalization-6703910-30-09-25.pdf \
  -o "$work/extension.pdf"
curl --fail --location --max-time 45 --silent --show-error \
  https://www.iitk.ac.in/data/tender/file/GeM-Bidding-8626545-24-11-25.pdf \
  -o "$work/cancel-notice.pdf"
curl --fail --location --max-time 45 --silent --show-error \
  https://www.iitk.ac.in/data/tender/file/GeM_Bid-Cancellation-6924530-27-11-25.pdf \
  -o "$work/cancel.pdf"
pdftotext -layout "$work/notice.pdf" "$work/notice.txt"
pdftotext -layout "$work/extension.pdf" "$work/extension.txt"
pdftotext -layout "$work/cancel-notice.pdf" "$work/cancel-notice.txt"
pdftotext -layout "$work/cancel.pdf" "$work/cancel.txt"
python3 -m engine --db "$work/official.sqlite" ingest \
  "$work/notice.txt" "$work/extension.txt" \
  "$work/cancel-notice.txt" "$work/cancel.txt" \
  "$work/notice.txt" "$work/extension.txt" \
  "$work/cancel-notice.txt" "$work/cancel.txt" >/dev/null
python3 -m engine --db "$work/official.sqlite" changes
