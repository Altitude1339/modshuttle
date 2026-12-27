#!/bin/sh
# dist/ModShuttle (made by build-linux.sh) → dist/ModShuttle-x86_64.AppImage: one file that starts with a double-click.
set -eu
cd "$(dirname "$0")/.."
TOOL=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
TOOL_SUM=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
START=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
START_SUM=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT
curl -fsSL -o "$work/tool" "$TOOL"
curl -fsSL -o "$work/start" "$START"
printf '%s  %s\n' "$TOOL_SUM" "$work/tool" "$START_SUM" "$work/start" | sha256sum -c --quiet
chmod +x "$work/tool"
app="$work/ModShuttle.AppDir"
mkdir "$app"
cp -a dist/ModShuttle "$app/app"
# These come from the user's own system. An older packed libstdc++ kept the graphics driver of a newer Linux from loading:
# "Could not initialize GLX", and no window (seen on Linux Mint, 2026-12-27).
for lib in libstdc++ libgcc_s libz libexpat libfreetype libfontconfig libdrm libgbm libGL libGLX libGLdispatch libEGL libX11 libX11-xcb libxcb libasound; do
  find "$app/app" -name "$lib.so.*" -delete
done
cp LICENSE "$app/"
cp modshuttle/data/icon.png "$app/modshuttle.png"
cat > "$app/modshuttle.desktop" <<'D'
[Desktop Entry]
Type=Application
Name=ModShuttle
Comment=PC mods on your own PS4 and PS5
Exec=AppRun
Icon=modshuttle
Categories=Utility;
D
cat > "$app/AppRun" <<'R'
#!/bin/sh
exec "$(dirname "$(readlink -f "$0")")/app/ModShuttle" "$@"
R
chmod +x "$app/AppRun"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$work/tool" --no-appstream --runtime-file "$work/start" "$app" dist/ModShuttle-x86_64.AppImage
APPIMAGE_EXTRACT_AND_RUN=1 dist/ModShuttle-x86_64.AppImage --version
echo "Ready: dist/ModShuttle-x86_64.AppImage"
