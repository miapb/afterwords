#!/usr/bin/env bash
# The last step of build.sh: adds the Python runtime to the folder Tauri made, completes the notices
# and makes the AppImage.
#
#   pack.sh <AppDir> <runtime folder> <AppImage to write> <appimagetool> <AppImage start file>
set -euo pipefail

app="$1" runtime="$2" file="$3" appimagetool="$4" start="$5"

# JBIG-KIT is under the GPL. Only the TIFF pictures loader brings it, and the app shows no TIFF.
rm -f "$app"/usr/lib/{libtiff.so.*,libjbig.so.*,libLerc.so.*}
find "$app/usr/lib" -name 'libpixbufloader-tiff.so' -delete
rm -rf "$app"/usr/share/doc/{libtiff*,libjbig*,liblerc*}
cache="$app/usr/lib/gdk-pixbuf-2.0/2.10.0/loaders.cache"
# One block a loader, with empty lines between.
awk 'BEGIN { RS = ""; ORS = "\n\n" } !/pixbufloader-tiff/' "$cache" > "$cache.new"
mv "$cache.new" "$cache"
needs="$(find "$app/usr" -type f \( -name '*.so*' -o -perm -u+x \) -exec readelf -d {} + 2>/dev/null | grep -E 'NEEDED.*\[lib(tiff|jbig|Lerc)' || true)"
[ -z "$needs" ] || { echo "Something needs a removed library: $needs" >&2; exit 1; }

# linuxdeploy copied the copyright file of every package it took a library from.
{
  echo
  echo '== Libraries from Ubuntu =='
  echo
  echo 'The Linux app also has the libraries that show its window (WebKitGTK, GTK and what they need), as'
  echo 'built by Ubuntu and not changed, apart from the folder they look for each other in. Each keeps its'
  echo 'own licence, many of them the LGPL. They are separate files in usr/lib that can be replaced, and'
  echo 'the licence texts are in usr/share/doc. To see the files, run the app with --appimage-extract.'
  echo 'The source of each package is at https://launchpad.net/ubuntu/+source/<source>/<version>:'
  echo
  for folder in "$app"/usr/share/doc/*/; do
    # shellcheck disable=SC2016 # dpkg-query's own fields
    dpkg-query --show --showformat '  ${binary:Package} (source ${source:Package} ${source:Version})\n' \
      "$(basename "$folder")"
  done | sort -u
  echo
  echo 'The start of the file, which opens the image, is from https://github.com/AppImage/type2-runtime'
  echo '(MIT), with squashfuse (BSD-2-Clause), libfuse (LGPL-2.1), zstd (BSD-3-Clause), zlib and musl (MIT).'
} >> "$app/usr/lib/AfterWords/THIRD_PARTY_NOTICES.txt"

cp -a "$runtime" "$app/usr/lib/AfterWords/runtime"
rm -f "$file"
# Blocks of 1 MB, the largest there are, make the file 19 MB smaller than the usual 128 KB. A first start takes
# about 0.2 s longer, later ones the same.
ARCH=x86_64 "$appimagetool" --no-appstream --runtime-file "$start" \
  --mksquashfs-opt -b --mksquashfs-opt 1M \
  --mksquashfs-opt -Xcompression-level --mksquashfs-opt 19 "$app" "$file"
