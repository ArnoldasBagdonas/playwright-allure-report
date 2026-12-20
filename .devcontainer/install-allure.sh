#!/bin/sh
set -eu
prefix=${1:?pass an installation directory}
version=2.34.1
digest=df13c5883429edd5041a24d6d072a8944e65274d1d76a441fd45d2585511349a
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT
curl -fsSL --retry 3 "https://repo.maven.apache.org/maven2/io/qameta/allure/allure-commandline/$version/allure-commandline-$version.tgz" -o "$archive"
echo "$digest  $archive" | sha256sum -c -
mkdir -p "$prefix"
tar -xzf "$archive" -C "$prefix" --strip-components=1
