"""
patch_cropfill.py — Replace letterbox with crop-to-fill (the actual fix)

The file you pasted still has the old pre-letterbox block:
    _scale = min(_tw / _src_w, _th / _src_h)   # 1920x1080 -> 720x405
which is why the output is a small strip in the middle of the canvas.

This patch replaces that block with crop-to-fill:
    _scale = max(_tw / _src_w, _th / _src_h)   # 1920x1080 -> 2276x1280
    then center-crop 720x1280                   # full frame, no bars

Run:  python patch_cropfill.py
"""

import os
import shutil
import sys
from datetime import datetime

TARGET = "remix_engine.py"
BACKUP = f"{TARGET}.bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def fail(msg):
    print(f"\n❌ PATCH ABORTED: {msg}")
    print("   Nothing was written.")
    sys.exit(1)


def apply(src, label, old, new, count=1):
    n = src.count(old)
    if n != count:
        fail(
            f"[{label}] expected {count} occurrence(s), found {n}.\n"
            f"Pattern head: {old[:160]!r}"
        )
    print(f"  ✅ [{label}] {count} replacement(s)")
    return src.replace(old, new)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, TARGET)
    if not os.path.isfile(path):
        fail(f"{TARGET} not found in {here}")

    with open(path, "r", encoding="utf-8") as f:
        src = f.read()

    # ---- The EXACT current pre-letterbox block in your file ----
    old_block = '''    # ---- PRE-LETTERBOX (once, before any effects) ----
    # Previously the letterbox ran per-segment inside the loop, forcing
    # CompositeVideoClip + np.dstack(3*[mask]) on every frame at encode
    # time. On a 143s source that's ~3500 float64 mask allocations.
    # Doing it once here means every effect works on 720x1280 uint8
    # frames instead of 1920x1080 float64 frames: ~4x less peak RAM.
    if (os.environ.get("REMIX_ADAPT_LANDSCAPE") == "1"
            and source.size[0] > source.size[1]
            and target_size[1] > target_size[0]):
        from moviepy.editor import CompositeVideoClip, ColorClip
        _src_w, _src_h = source.size
        _tw, _th = target_size
        _scale = min(_tw / _src_w, _th / _src_h)
        _new_w = int(_src_w * _scale) & ~1
        _new_h = int(_src_h * _scale) & ~1
        print(f"  📱 Pre-letterboxing {_src_w}x{_src_h} → {_new_w}x{_new_h} "
              f"in {_tw}x{_th} canvas (once, before effects)")
        _inner = source.fx(resize, (_new_w, _new_h)).set_position("center")
        _bg = ColorClip(size=target_size,
                        color=np.zeros(3, dtype=np.uint8),
                        duration=source.duration)
        _letterboxed = CompositeVideoClip(
            [_bg, _inner],
            size=target_size,
            bg_color=np.zeros(3, dtype=np.uint8),
        )
        # Preserve the original close() so the ffmpeg pipe still dies
        _orig_source_close = source.close
        def _close_preletterboxed():
            try:
                _letterboxed.close()
            except Exception:
                pass
            try:
                _orig_source_close()
            except Exception:
                pass
        _letterboxed.close = _close_preletterboxed
        source = _letterboxed
'''

    new_block = '''    # ---- CROP-TO-FILL (once, before any effects) ----
    # Scale source to COVER the target canvas, then center-crop the
    # overflow. For 1920x1080 into 720x1280:
    #   scale = max(720/1920, 1280/1080) = 1.185 -> 2276x1280
    #   center-crop 720x1280 -> full frame filled, no black bars.
    # Every effect then runs on 720x1280 uint8 frames.
    if (os.environ.get("REMIX_ADAPT_LANDSCAPE") == "1"
            and source.size[0] > source.size[1]
            and target_size[1] > target_size[0]):
        _src_w, _src_h = source.size
        _tw, _th = target_size
        _scale = max(_tw / _src_w, _th / _src_h)
        _new_w = int(_src_w * _scale) & ~1
        _new_h = int(_src_h * _scale) & ~1
        print(f"  📱 Crop-to-fill {_src_w}x{_src_h} → {_new_w}x{_new_h} "
              f"→ center-crop {_tw}x{_th} (once, before effects)")
        _scaled = source.fx(resize, (_new_w, _new_h))
        _cx = max(0, (_new_w - _tw) // 2)
        _cy = max(0, (_new_h - _th) // 2)
        _cropped = _scaled.fx(vfx_crop,
                              x1=_cx, y1=_cy,
                              x2=_cx + _tw, y2=_cy + _th)
        _orig_source_close = source.close
        def _close_cropped():
            try:
                _cropped.close()
            except Exception:
                pass
            try:
                _orig_source_close()
            except Exception:
                pass
        _cropped.close = _close_cropped
        source = _cropped
'''

    src = apply(src, "crop-to-fill replacing letterbox", old_block, new_block)

    shutil.copy2(path, os.path.join(here, BACKUP))
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)

    print()
    print("=" * 60)
    print("✅ Crop-to-fill applied")
    print(f"   Backup: {BACKUP}")
    print("=" * 60)
    print()
    print("Syntax check:  python -c \"import remix_engine; print('OK')\"")
    print("Then restart app.py and re-run the 143s clip.")
    print()
    print("Watch for this line in the log:")
    print("  📱 Crop-to-fill 1920x1080 → 2276x1280 → center-crop 720x1280")
    print("If you see 'Pre-letterboxing' instead, the patch didn't take.")
    print()
    print(f"Undo: copy {BACKUP} {TARGET}")


if __name__ == "__main__":
    main()