import bpy, sys, os
out, name = sys.argv[sys.argv.index("--") + 1:]
s = bpy.context.scene
total = len(range(s.frame_start, s.frame_end + 1, s.frame_step))
done = [0]
def frame(*_):
    done[0] += 1
    print(f"TOASTER {done[0]} {total}", flush=True)
bpy.app.handlers.render_post.append(frame)
try:   # a fresh Blender has no GPU chosen yet
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try: prefs.compute_device_type = kind
        except TypeError: continue
        prefs.refresh_devices()
        if any(d.type == kind for d in prefs.devices):
            for d in prefs.devices: d.use = d.type == kind
            s.cycles.device = "GPU"
            break
except Exception as e:
    print("GPU setup skipped:", e)
img = s.render.image_settings
video = total > 1
if hasattr(img, "media_type"):          # Blender 5+
    img.media_type = "VIDEO" if video else "IMAGE"
img.file_format = "FFMPEG" if video else "PNG"
if video:
    s.render.ffmpeg.format = "MPEG4"
    s.render.ffmpeg.codec = "H264"
    s.render.ffmpeg.audio_codec = "AAC"
s.render.use_file_extension = True
s.render.filepath = os.path.join(out, name + ("_" if video else ""))
bpy.ops.render.render(animation=video, write_still=not video)
