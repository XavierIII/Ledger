import subprocess
import sys
import time
from pathlib import Path
from service import PORT

if __name__ == "__main__":
    children = []
    try:
        for role in PORT:
            children.append(subprocess.Popen([sys.executable,str(Path(__file__).with_name("service.py")),role]))
        while all(p.poll() is None for p in children):
            time.sleep(.3)
    except KeyboardInterrupt:
        pass
    finally:
        for p in children:
            p.terminate()
        for p in children:
            p.wait()
