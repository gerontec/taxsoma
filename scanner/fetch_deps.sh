#!/bin/bash
# Downloads the OCR dependencies (not in git): Tesseract4Android 4.9.0 openmp (Apache-2.0) and the
# German tessdata_fast model (Apache-2.0); checks the pinned SHA-256 sums.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p deps assets/tessdata
get() {  # url target sha256
    if [ ! -f "$2" ] || ! echo "$3  $2" | sha256sum -c --quiet - 2>/dev/null; then
        curl -fsSL -o "$2.tmp" "$1"
        echo "$3  $2.tmp" | sha256sum -c --quiet -
        mv "$2.tmp" "$2"
    fi
}
get https://jitpack.io/com/github/adaptech-cz/tesseract4android/tesseract4android-openmp/4.9.0/tesseract4android-openmp-4.9.0.aar \
    deps/t4a.aar 02b5968cc482ef6162dcdecad0000cc28f120becc089ccca2eefb8fadc12ab2b
get https://github.com/tesseract-ocr/tessdata_fast/raw/main/deu.traineddata \
    assets/tessdata/deu.traineddata 19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d
if [ ! -f deps/t4a/classes.jar ]; then
    rm -rf deps/t4a && mkdir -p deps/t4a && (cd deps/t4a && unzip -q ../t4a.aar)
fi
echo "deps ok"
