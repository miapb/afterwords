Invented test sounds: a 440 Hz tone, made with ffmpeg. No voice, nobody's recording.

| File | What it stands for | Made with |
| --- | --- | --- |
| `tone.m4a` | A phone recording: AAC, 48 kHz, stereo, 2 s | `ffmpeg -f lavfi -i sine=frequency=440:duration=2:sample_rate=48000 -ac 2 -af volume=1.6 -c:a aac -b:a 48k tone.m4a` |
| `tone.mp4` | A call saved with its picture: H.264 and AAC, 16 kHz, mono, 2 s, with the index at the front | `ffmpeg -f lavfi -i color=c=gray:s=64x64:r=5:d=2 -f lavfi -i sine=frequency=440:duration=2:sample_rate=16000 -c:v libx264 -c:a aac -b:a 24k -movflags +faststart tone.mp4` |
| `lossless.m4a` | An iPhone recording set to Lossless: Apple Lossless, 24 bit, 48 kHz, 0.2 s | `ffmpeg -f lavfi -i sine=frequency=440:duration=0.2:sample_rate=48000 -af volume=1.6 -sample_fmt s32p -c:a alac lossless.m4a` |
| `silent.mp4` | A picture without sound | `ffmpeg -f lavfi -i color=c=gray:s=64x64:r=5:d=1 -c:v libx264 silent.mp4` |
