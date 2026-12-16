"""Read advisory profile once; no monitoring or network."""
import os,json
from pathlib import Path
try:
    mode=json.loads((Path(os.environ.get('ASTRA_LEAN_HOME',str(Path.home()/'.astra-lean'))).expanduser()/'profile.json').read_text(encoding='utf-8')).get('mode')
except (OSError,ValueError,AttributeError):
    mode=None
print(json.dumps({'mode':mode if mode in ('off','economy','balanced','unrestricted') else 'balanced'}))
