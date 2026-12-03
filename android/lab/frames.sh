#!/bin/zsh
# Turns a local video into a lab clip: PNG frames at 10 fps and capture size, plus clip.json (android/lab/README.md).
# ffmpeg's area scaler is not PixelCopy's scaler; HDR comes out as PQ/HLG code values (no tone mapping), as PixelCopy
# hands them over on a TV, so pass the transfer along.
#   android/lab/frames.sh VIDEO OUTDIR [WxH=64x36] [SDR|PQ|HLG=SDR] [START=0] [SECONDS=20]
set -euo pipefail
video=${1:?video file}; out=${2:?output directory}
size=${3:-64x36}; transfer=${4:-SDR}; start=${5:-0}; secs=${6:-20}
ffmpeg=${FFMPEG:-$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)}
w=${size%x*}; h=${size#*x}
mkdir -p "$out"
existing=("$out"/*.png(N))
if (( ${#existing} )); then echo "$out already holds frames, pick an empty directory" >&2; exit 1; fi
"$ffmpeg" -hide_banner -loglevel error -ss "$start" -t "$secs" -i "$video" \
  -vf "fps=10,scale=${w}:${h}:flags=area,format=rgb24" -start_number 0 "$out/%05d.png"
printf '{"transfer":"%s","width":%d,"height":%d,"fps":10}\n' "$transfer" "$w" "$h" > "$out/clip.json"
frames=("$out"/*.png(N))
echo "${#frames} frames -> $out"
