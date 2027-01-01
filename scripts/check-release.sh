#!/usr/bin/env bash
# Keep the two source packages and runnable examples on one release version.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
version_of() {
    sed -n 's/^[[:space:]]*version: "\([^"]*\)"[[:space:]]*$/\1/p' "$1"
}
version="$(version_of pkg/limiter/package.blood)"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*)?$ ]] || { echo "Missing or invalid package version" >&2; exit 1; }

for manifest in pkg/http_adapter/package.blood examples/*/package.blood; do
    [[ "$(version_of "$manifest")" == "$version" ]] || { echo "Version mismatch: $manifest" >&2; exit 1; }
done

first_release="$(awk '/^## / { print; exit }' CHANGELOG.md)"
[[ "$first_release" == "## $version" || "$first_release" == "## $version ("*")" ]] || {
    echo "Top CHANGELOG entry does not match package version $version" >&2
    exit 1
}
printf 'Release metadata aligned: %s\n' "$version"
