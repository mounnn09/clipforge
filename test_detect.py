import time
from pathlib import Path
from clipforge import vision

t0 = time.time()
p = Path("data/uploads/gta5_nocopyright_gameplay_6min.mp4")
scenes = vision.detect_scenes(p)
dur = time.time() - t0

print(f"Scanned {p.name} in {dur:.2f}s:")
print(f"Total scenes detected: {len(scenes)}")
for s in scenes:
    print(f"  Scene {s['scene_idx']}: {s['start']:.1f}s -> {s['end']:.1f}s (duration: {s['duration']:.1f}s, keyframe: {s['keyframe_sec']:.1f}s)")
