import sys
from pathlib import Path
from meetingnotes import audio_import
from meetingnotes.app import build_deps
from meetingnotes.db.connection import migrate
d=build_deps(); c=d.connect(); migrate(c)
for f in sys.argv[1:]:
    m=audio_import.import_file(d,c,Path(f),title='t',space=None,engine=None,label_speakers=True,started_at=None)
    print(f,sorted((d.data_dir/'audio'/str(m.id)).iterdir()))
