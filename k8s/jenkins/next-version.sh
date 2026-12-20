#!/bin/sh
set -eu

released=$(git tag --points-at HEAD --list 'v[0-9]*' --sort=-v:refname | head -n 1)
if [ -n "$released" ]; then
    echo "released ${released#v}"
    exit 0
fi

last=$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || true)
range=${last:+$last..}HEAD
subjects=$(git log --no-merges --format=%s "$range")
bodies=$(git log --no-merges --format=%b "$range")
matches() { printf '%s\n' "$1" | grep -qE "$2"; }

IFS=. read -r major minor patch <<VERSION
${last#v}
VERSION
major=${major:-0} minor=${minor:-0} patch=${patch:-0}

if matches "$subjects" '^[a-z]+(\([^)]*\))?!:' || matches "$bodies" '^BREAKING[ -]CHANGE:'; then
    change=major
elif matches "$subjects" '^feat(\([^)]*\))?:'; then
    change=minor
elif matches "$subjects" '^(fix|perf)(\([^)]*\))?:'; then
    change=patch
else
    echo none
    exit 0
fi
[ "$major" != 0 ] || [ "$change" != major ] || change=minor

case $change in
    major) echo "new $((major + 1)).0.0" ;;
    minor) echo "new $major.$((minor + 1)).0" ;;
    patch) echo "new $major.$minor.$((patch + 1))" ;;
esac
