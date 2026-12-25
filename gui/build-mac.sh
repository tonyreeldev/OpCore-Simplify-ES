#!/bin/bash
# Builds dist/OpCoreSimplify-<version>-<intel|apple-silicon>.dmg: the Avalonia GUI, an embedded Python and the code.
# Run from any folder: gui/build-mac.sh <x64|arm64> [version]
set -euo pipefail
arch=${1:-}
version=${2:-$(date +%Y.%m.%d)}
gui=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$gui")

# SHA-256 of cpython-*-install_only_stripped.tar.gz as published in the python-build-standalone release.
py_version=3.14.11 py_release=20261215
case "$arch" in
  x64) py_arch=x86_64 label=intel py_sha=9e108fdb39f20ebcd1e618c3ece8d34e9b98731429e5f81729c867e94604b191 ;;
  arm64) py_arch=aarch64 label=apple-silicon py_sha=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c ;;
  *) echo "Uso: gui/build-mac.sh <x64|arm64> [versión]" >&2; exit 1 ;;
esac
certifi='certifi==2026.11.20'  # the only third-party module the code imports
dotnet=$(command -v dotnet || echo "$HOME/.dotnet/dotnet")

# Outside gui/, so that building both architectures at once does not mix their intermediate files.
obj="$repo/build/mac-$arch"
work="$obj/payload" app="$obj/dmg/OpCore Simplify.app"
rm -rf "$work" "$obj/dmg" "$obj/publish" "$obj/src" "$obj/payload.zip" "$obj/icon.iconset"
mkdir -p "$work" "$app/Contents/MacOS" "$app/Contents/Resources" "$obj/icon.iconset" "$repo/dist"

tarball="$obj/python-$py_version-$py_arch.tar.gz"
if ! echo "$py_sha  $tarball" | shasum -a 256 -c - >/dev/null 2>&1; then
  curl -fsSL -o "$tarball" "https://github.com/astral-sh/python-build-standalone/releases/download/$py_release/cpython-$py_version%2B$py_release-$py_arch-apple-darwin-install_only_stripped.tar.gz"
fi
echo "$py_sha  $tarball" | shasum -a 256 -c - >/dev/null || { echo "El Python descargado no coincide con el hash fijado." >&2; exit 1; }
tar -xzf "$tarball" -C "$work"
# Without what the code never uses: headers, Tk, IDLE and pip.
py="$work/python" lib="$work/python/lib/python${py_version%.*}"
mv "$py/bin/python${py_version%.*}" "$obj/python3"
rm -rf "$py/bin" "$py/include" "$py/share" "$py"/lib/{tcl,tk,itcl,thread,libtcl,libtk,pkgconfig}* \
  "$lib"/{idlelib,tkinter,turtledemo,ensurepip,test,site-packages} "$lib"/lib-dynload/_tkinter* "$lib"/config-*
mkdir "$py/bin" && mv "$obj/python3" "$py/bin/python3"

# The code root goes on sys.path (gui_bridge.py adds it), so certifi is installed there too.
python3 -m pip install --quiet --disable-pip-version-check --no-deps --no-compile --target "$work" "$certifi"
cp "$repo/OpCore-Simplify.py" "$repo/updater.py" "$work"
# Only the Python code and datasets: the tools (iasl, macserial) are downloaded when needed.
rsync -a --exclude __pycache__ --exclude '*.exe' --exclude 'macserial*' --exclude 'iasl-*' "$repo/Scripts" "$work/"
(cd "$work" && zip -qr -X "$obj/payload.zip" .)  # links become files: .NET does not extract links

rsync -a --exclude bin --exclude obj "$gui/" "$obj/src/"
"$dotnet" publish "$obj/src/OpCoreSimplify.Gui.csproj" -c Release -r "osx-$arch" --self-contained --nologo -v quiet \
  "-p:PayloadZip=$obj/payload.zip" -p:PublishSingleFile=true -p:EnableCompressionInSingleFile=true -p:DebugType=none \
  -o "$obj/publish"
cp "$obj/publish/OpCoreSimplify" "$obj"/publish/*.dylib "$app/Contents/MacOS/"

for size in 16 32 128 256; do
  sips -z $size $size "$gui/Assets/app.png" --out "$obj/icon.iconset/icon_${size}x$size.png" >/dev/null
  [ $size = 256 ] || sips -z $((size * 2)) $((size * 2)) "$gui/Assets/app.png" --out "$obj/icon.iconset/icon_${size}x$size@2x.png" >/dev/null
done
iconutil -c icns "$obj/icon.iconset" -o "$app/Contents/Resources/app.icns"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleIdentifier</key><string>io.github.tonyreeldev.opcoresimplify</string>
	<key>CFBundleName</key><string>OpCore Simplify</string>
	<key>CFBundleDisplayName</key><string>OpCore Simplify</string>
	<key>CFBundleExecutable</key><string>OpCoreSimplify</string>
	<key>CFBundleIconFile</key><string>app</string>
	<key>CFBundlePackageType</key><string>APPL</string>
	<key>CFBundleShortVersionString</key><string>$version</string>
	<key>CFBundleVersion</key><string>$version</string>
	<key>CFBundleDevelopmentRegion</key><string>es</string>
	<key>LSMinimumSystemVersion</key><string>13.0</string>
	<key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
	<key>NSHighResolutionCapable</key><true/>
	<key>NSRemovableVolumesUsageDescription</key><string>Para copiar la EFI y macOS al pendrive que elijas.</string>
</dict>
</plist>
PLIST
plutil -lint -s "$app/Contents/Info.plist"

# Ad hoc signature: free, and Apple Silicon does not run unsigned code. macOS still asks to allow the app the first time.
codesign --force --sign - "$app"/Contents/MacOS/*.dylib
codesign --force --sign - "$app"
codesign --verify --strict --deep "$app"

ln -s /Applications "$obj/dmg/Applications"
dmg="$repo/dist/OpCoreSimplify-$version-$label.dmg"
hdiutil create -quiet -ov -format UDZO -volname "OpCore Simplify" -srcfolder "$obj/dmg" "$dmg"
ls -lh "$dmg"
