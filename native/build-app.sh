#!/bin/zsh
set -euo pipefail
project_dir="$(cd "$(dirname "$0")/.." && pwd)"
app_dir="${BLOOM_APP_OUTPUT:-$project_dir/.build/BloomGauge.app}"
channel="${BLOOM_RELEASE_CHANNEL:-local}"
identity="${BLOOM_SIGN_IDENTITY:--}"
# One app: every channel has the same executable name (release-manifest.py: EXECUTABLE).
executable=BloomDashboardBeta
if [[ -L "$app_dir" || "$app_dir" != "$project_dir/.build/"* ]]; then
    echo 'Build only into a non-symlink staging path inside .build.' >&2; exit 1
fi
/usr/bin/python3 - "$app_dir" "$project_dir/.build" <<'PYCODE'
import pathlib,sys
if not pathlib.Path(sys.argv[1]).resolve().is_relative_to(pathlib.Path(sys.argv[2]).resolve()):
    raise SystemExit('Output must remain inside build staging.')
PYCODE
runtime_dir="$project_dir/.build/portable-runtime"
if [[ ! -x "$runtime_dir/python/bin/python3" || ! -f "$runtime_dir/provenance.json" ]]; then
    echo 'Prepare the portable runtime first: python3 native/prepare-runtime.py' >&2; exit 1
fi
if [[ ! -f "$project_dir/dist/local/index.html" ]]; then echo 'Build the local UI first.' >&2; exit 1; fi
sparkle_root="$project_dir/.build/sparkle"
/usr/bin/python3 "$project_dir/native/prepare-sparkle.py" --verify
sparkle_framework="$sparkle_root/Sparkle.xcframework/macos-arm64_x86_64/Sparkle.framework"
# Empty staging prevents stale private files or obsolete executable code surviving.
rm -rf "$app_dir"
mkdir -p "$app_dir/Contents/MacOS" "$app_dir/Contents/Resources/web" "$project_dir/.build/module-cache"
mkdir -p "$app_dir/Contents/Frameworks"
/usr/bin/ditto "$sparkle_framework" "$app_dir/Contents/Frameworks/Sparkle.framework"
# BloomGauge is not sandboxed. Official Sparkle guidance permits omitting these
# optional XPC services; keep its non-sandboxed Autoupdate and Updater helpers.
rm -rf "$app_dir/Contents/Frameworks/Sparkle.framework/Versions/B/XPCServices"
rm -f "$app_dir/Contents/Frameworks/Sparkle.framework/XPCServices"
resources="$app_dir/Contents/Resources"
/usr/bin/clang -O2 -mmacosx-version-min=14.0 -fobjc-arc -framework Foundation -framework IOKit "$project_dir/native/telemetry.m" -o "$project_dir/.build/telemetry"
/usr/bin/swiftc -O -target arm64-apple-macos14 -module-cache-path "$project_dir/.build/module-cache" -F "$app_dir/Contents/Frameworks" -framework Sparkle -Xlinker -rpath -Xlinker @executable_path/../Frameworks -framework AppKit -framework WebKit -framework ServiceManagement -framework UserNotifications "$project_dir/native/App.swift" "$project_dir/native/Updates.swift" "$project_dir/native/CachePermission.swift" "$project_dir/native/NotificationRelay.swift" "$project_dir/native/MenuBarPanel.swift" "$project_dir/native/BloomMark.swift" -o "$app_dir/Contents/MacOS/$executable"
/usr/bin/swiftc -O -target arm64-apple-macos14 -module-cache-path "$project_dir/.build/module-cache" -framework AppKit -framework CoreImage "$project_dir/native/qr.swift" -o "$project_dir/.build/qr"
# Guardian's modules (native/guardian_*.py) are private for now. Only the public tree builds
# without them, and it says so: native/PUBLIC_TREE (the public sync writes it) or
# BLOOM_PUBLIC_TREE=1. Every other tree must have every one it lists, so a lost or partial
# checkout can't ship without Guardian; and a tree marked public must have none of them.
guardian_modules=("$project_dir"/native/guardian_*.py(N))
public_tree=0
if [[ "${BLOOM_PUBLIC_TREE:-}" == 1 || -e "$project_dir/native/PUBLIC_TREE" ]]; then public_tree=1; fi
if (( public_tree && ${#guardian_modules} )); then
    echo "This tree is marked public (native/PUBLIC_TREE or BLOOM_PUBLIC_TREE=1) but has Guardian's private modules. In the private tree, remove the marker." >&2; exit 1
fi
while IFS= read -r resource; do
    case "$resource" in
        ''|'#'*) continue ;;
        telemetry|qr) cp "$project_dir/.build/$resource" "$resources/" ;;
        push_vendor) cp -R "$runtime_dir/push_vendor" "$resources/" ;;
        guardian_*)
            [[ "$resource" != */* ]] || exit 1
            if [[ -f "$project_dir/native/$resource" ]]; then cp "$project_dir/native/$resource" "$resources/"
            elif (( public_tree )); then echo "Skipping $resource: the public tree has no Guardian (private for now)." >&2
            else echo "Missing private module native/$resource. Only the public tree (native/PUBLIC_TREE or BLOOM_PUBLIC_TREE=1) builds without Guardian." >&2; exit 1; fi ;;
        *) [[ "$resource" != */* ]] || exit 1; cp "$project_dir/native/$resource" "$resources/" ;;
    esac
done < "$project_dir/native/bundle-resources.txt"
cp -R "$runtime_dir/python" "$resources/python"
cp -R "$runtime_dir/python-licenses" "$resources/python-licenses"
cp "$runtime_dir/provenance.json" "$resources/runtime-provenance.json"
cp "$project_dir/THIRD_PARTY_NOTICES.md" "$resources/"
cp "$sparkle_root/LICENSE" "$resources/SPARKLE_LICENSE"
cp "$sparkle_root/provenance.json" "$resources/sparkle-provenance.json"
cp -R "$project_dir/dist/local/." "$resources/web/"
chmod +x "$resources/"*.command
# The app icon (logo option A, BloomMark.swift): every iconset size drawn at its own pixel size.
/usr/bin/swiftc -O -module-cache-path "$project_dir/.build/module-cache" -framework AppKit "$project_dir/native/app-icon.swift" "$project_dir/native/BloomMark.swift" -o "$project_dir/.build/app-icon"
"$project_dir/.build/app-icon" "$project_dir/.build/Bloom.iconset"
/usr/bin/iconutil -c icns "$project_dir/.build/Bloom.iconset" -o "$resources/Bloom.icns"
# Save paths relative to the bundle; no developer home paths in the manifest.
/usr/bin/python3 "$project_dir/native/release-manifest.py" "$app_dir" "$channel"
# Sign nested Mach-O code inside out. No broad library-validation exemption.
sign_options=(--force --sign "$identity")
if [[ "$identity" != '-' ]]; then
    sign_options+=(--options runtime --timestamp)
else
    # An ad-hoc identity has no Team ID. Hardened library validation therefore
    # rejects even our bundled/re-signed Python extensions. Developer previews
    # use ordinary ad-hoc signatures; customer Developer ID builds keep hardened
    # runtime and same-team library validation, without exemption entitlements.
    sign_options+=(--options 0)
fi
while IFS= read -r -d '' executable; do
    if /usr/bin/file -b "$executable" | /usr/bin/grep -q 'Mach-O'; then
        /usr/bin/codesign "${sign_options[@]}" "$executable"
    fi
done < <(/usr/bin/find "$app_dir/Contents" -path "$app_dir/Contents/Frameworks" -prune -o -type f -print0)
# Explicit inside-out bundle signing preserves Sparkle helper metadata. Never
# rely on --deep signing, and never give the main app a library-validation bypass.
embedded_sparkle="$app_dir/Contents/Frameworks/Sparkle.framework"
/usr/bin/codesign "${sign_options[@]}" --preserve-metadata=identifier,entitlements "$embedded_sparkle/Versions/B/Autoupdate"
/usr/bin/codesign "${sign_options[@]}" --preserve-metadata=identifier,entitlements "$embedded_sparkle/Versions/B/Updater.app"
/usr/bin/codesign "${sign_options[@]}" --preserve-metadata=identifier,entitlements "$embedded_sparkle"
/usr/bin/codesign "${sign_options[@]}" "$app_dir"
/usr/bin/codesign --verify --deep --strict "$app_dir"
echo "$app_dir"
