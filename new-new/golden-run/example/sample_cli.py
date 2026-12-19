"""sample_cli.py - a tiny CLI with volatile output, used by golden-run.example.json and the tests."""
import datetime
import hashlib
import os
import sys
import uuid

name = sys.argv[1] if len(sys.argv) > 1 else "world"
if name == "--fail":
    print("error: refused", file=sys.stderr)
    sys.exit(3)
greeting = os.environ.get("GREETING", "hello")
print(f"{greeting}, {name}")
print(f"run id {uuid.uuid4()}")
print(f"started {datetime.datetime.now().isoformat()}")
print(f"digest {hashlib.sha256(name.encode()).hexdigest()}")
print(f"cwd {os.getcwd()}")
data = sys.stdin.read()
if data:
    print(f"stdin had {len(data.splitlines())} line(s)")
os.makedirs("out", exist_ok=True)
with open(os.path.join("out", "report.txt"), "w", encoding="utf-8") as fh:
    fh.write(f"report for {name}\ngenerated {datetime.datetime.now().isoformat()}\n")
