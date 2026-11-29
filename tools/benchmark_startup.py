"""Measure process start -> Qt window exposed, using an explicit diagnostic exit."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--exe",type=Path)
    parser.add_argument("--runs",type=int,default=3)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    folder=root/"artifacts"
    folder.mkdir(exist_ok=True)
    records=[]
    base=[str(args.exe.resolve())] if args.exe else [sys.executable,str(root/"run.py")]
    for index in range(args.runs):
        probe=folder/f"startup-probe-{index}.json"
        if probe.exists(): probe.unlink()
        started=time.perf_counter()
        process=subprocess.run([*base,"--startup-probe",str(probe),"--diagnostics-dir",str(folder)],
                               cwd=root,timeout=30,check=True)
        result=json.loads(probe.read_text(encoding="utf-8"))
        records.append({"milliseconds":round((result["ready_perf_counter"]-started)*1000,1),
                        "print_screen":result["print_screen"]})
    report={"command":base,"definition":"process launch to Qt window exposed",
            "runs":records,"median_ms":statistics.median(r["milliseconds"] for r in records)}
    output=folder/("startup-native.json" if args.exe else "startup-python.json")
    output.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report))


if __name__=="__main__":
    main()
