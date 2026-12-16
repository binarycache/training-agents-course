"""Rebuild diagnose_records.jsonl from a job's logs. Usage: python3 -I fetch_from_logs.py <job_id> <out.jsonl>"""
import sys, subprocess, base64, gzip, os
logs = subprocess.run(["hf", "jobs", "logs", sys.argv[1]], capture_output=True, text=True).stdout
parts = [l.split("[blob] ", 1)[1].strip() for l in logs.splitlines() if "[blob] " in l]
if not parts or parts[-1] != "END":
    sys.exit("no complete [blob] section in the logs")
data = gzip.decompress(base64.b64decode("".join(parts[:-1]))).decode()
os.makedirs(os.path.dirname(sys.argv[2]) or ".", exist_ok=True)
open(sys.argv[2], "w").write(data)
print(len(data.splitlines()), "records")
