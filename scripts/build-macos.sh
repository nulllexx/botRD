#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(uname -sm) == 'Darwin arm64' ]] || { echo 'Run on Apple silicon without Rosetta' >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
out="$work/release"
mkdir "$out"
# Use the same Codon release as Linux, with the Darwin compiler and runtime.
curl_prefix=$(brew --prefix curl)
"$curl_prefix/bin/curl" --version | grep -w wss
curl -fsSL --retry 3 https://github.com/exaloop/codon/releases/download/v0.20.9/codon-darwin-arm64.tar.gz -o "$work/codon.tar.gz"
echo "d012cdafe6b1c54de09a03bacaad6358d30bf6517d923bfcaf0d39601cafd59f  $work/codon.tar.gz" | shasum -a 256 -c -
mkdir "$work/codon"
tar -xzf "$work/codon.tar.gz" -C "$work/codon" --strip-components=1
export PATH="$work/codon/bin:$PATH"
export LIBRARY_PATH="$curl_prefix/lib${LIBRARY_PATH:+:$LIBRARY_PATH}"
python3 -m venv "$work/venv"
"$work/venv/bin/python" -m pip install -r requirements.txt
# Leave the developer's target directory untouched when this compiler goes away.
mkdir -p "$work/build/deploy"
cp -R Makefile botrd tests "$work/build/"
cp deploy/check_token.py "$work/build/deploy/"
make -C "$work/build" test PYTHON="$work/venv/bin/python"

# The executable's default search paths refer to the temporary compiler.
mkdir "$out/lib" "$out/botrd"
cp botrd/*.json "$out/botrd/"
cp "$work/codon/lib/codon/"{libcodonrt,libomp,libgfortran.5,libquadmath.0,libgcc_s.1.1}.dylib "$out/lib/"
bin="$out/botrd-bin"
install -m 755 "$work/build/target/botrd" "$bin"
otool -L "$bin" | grep -F "$curl_prefix/lib/libcurl"
while IFS= read -r path; do
    install_name_tool -delete_rpath "$path" "$bin"
done < <(otool -l "$bin" | awk '/cmd LC_RPATH/ {getline; getline; sub(/^ *path /,""); sub(/ \(offset [0-9]+\)$/,""); print}')
install_name_tool -add_rpath '@executable_path/lib' "$bin"
codesign --force --sign - "$bin"
for file in "$bin" "$out"/lib/*.dylib; do
    lipo "$file" -verify_arch arm64
done
# No credentials or network calls. Check the packaged executable loads its runtime.
(cd "$out" && env -u DISCORD_TOKEN ./botrd-bin > "$work/start.log" 2>&1) && exit 1
grep -F 'DISCORD_TOKEN is not set' "$work/start.log"

COPYFILE_DISABLE=1 tar -czf "$work/botrd-macos-arm64.tar.gz" -C "$out" .
mv "$work/botrd-macos-arm64.tar.gz" .
