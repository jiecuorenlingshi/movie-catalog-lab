"""Reproduce finite TLA+ checks and five deliberate counterexample checks.

Usage: python scripts/verify_import_formal.py --download
Requires Java (TLC 1.7.4 works with the locally installed Java 8). No pip package.
The official pinned JAR is verified by SHA256; it is excluded from source ZIPs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
URL = "https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar"
SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
MUTANTS = {
    "AtomicCommit":"AtomicVisibility", "ConsumeOnce":"AtMostOnce",
    "CheckExpiry":"NoExpiredAdmission", "CheckPermit":"NoUnauthorizedAdmission",
    "BindChoices":"ReplayBoundToChoices",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--download",action="store_true")
    parser.add_argument("--java",default="java")
    parser.add_argument("--accounts",action="store_true",help="Verify the bounded account-isolation model")
    args = parser.parse_args()
    jar = ROOT / ".tmp/security/tla2tools.jar"
    if not jar.exists():
        if not args.download:
            raise SystemExit("TLC missing; re-run with --download to obtain the pinned official release")
        jar.parent.mkdir(parents=True,exist_ok=True)
        urllib.request.urlretrieve(URL,jar)
    if hashlib.sha256(jar.read_bytes()).hexdigest() != SHA256:
        raise SystemExit("TLC checksum mismatch; refusing to run")
    model = "AccountIsolation" if args.accounts else "ImportProtocol"
    mutants = {"CheckOwner":"NoCrossPrivateAccess", "BindPreviewOwner":"NoCrossPreview",
        "BindReceiptOwner":"NoCrossReceipt", "BindCacheOwner":"NoCrossCache",
        "CheckLive":"AuthenticatedAccess", "CheckAdmin":"AdminOnly",
        "CheckLocalClaim":"LocalLegacyClaim", "CheckCSRF":"CSRFBound"} if args.accounts else MUTANTS
    out = ROOT / ("artifacts/formal/accounts" if args.accounts else "artifacts/formal")
    out.mkdir(parents=True,exist_ok=True)
    spec = ROOT / f"formal/{model}.tla"
    config = (ROOT / f"formal/{model}.cfg").read_text(encoding="utf-8")
    runs = []
    with tempfile.TemporaryDirectory(prefix="engine-formal-") as temporary:
        work = Path(temporary)
        shutil.copyfile(spec,work/spec.name)
        for name, expected in [("baseline",None),*mutants.items()]:
            current = config if expected is None else config.replace(f"{name} = TRUE",f"{name} = FALSE")
            (work/f"{model}.cfg").write_text(current,encoding="utf-8")
            command = [args.java,"-Xmx1024m","-XX:+UseParallelGC","-cp",str(jar),
                       "tlc2.TLC","-workers","2","-seed","42","-fp","0",
                       "-metadir",str(work/name),"-config",f"{model}.cfg",f"{model}.tla"]
            result = subprocess.run(command,cwd=work,capture_output=True,timeout=180)
            log = (result.stdout+result.stderr).decode("utf-8",errors="replace")
            (out/f"{name}.log").write_text(log,encoding="utf-8")
            passed = (result.returncode == 0 and "Model checking completed. No error" in log and
                      "0 states left on queue" in log) if expected is None else (
                      result.returncode == 12 and f"Invariant {expected} is violated" in log)
            counts = re.findall(r"([\d,]+) states generated, ([\d,]+) distinct states found, ([\d,]+) states left on queue",log)
            run = dict(name=name,passed=passed,exit_code=result.returncode,expected_counterexample=expected,
                       counts=counts[-1] if counts else None,log=(out/f"{name}.log").relative_to(ROOT).as_posix())
            runs.append(run)
            print(json.dumps(run),flush=True)
    report = dict(tool="TLC 2.19 / TLA+ tools v1.7.4",download=URL,jar_sha256=SHA256,
                  spec_sha256=hashlib.sha256(spec.read_bytes()).hexdigest(),
                  config_sha256=hashlib.sha256(config.encode()).hexdigest(),
                  scope=({"actors":2,"sessions":2,"preview_owners":2,"receipt_owners":2,"cache_owners":2,
                          "roles":["admin","member"],"claim_limit":1,"csrf_states":2,"locations":2}
                         if args.accounts else {"tokens":2,"requests":2,"rows_per_batch":2,"attempted_commits_per_token":2}),
                  claim="Finite model checking, not a machine-checked refinement proof of Python or an unbounded proof.",runs=runs)
    (out/"report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    return 0 if all(r["passed"] for r in runs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
