"""Build an Orca restore command for the current host. Creation is opt-in and disabled."""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("schedule", choices=["daily", "urgent"])
    parser.add_argument("--bot", required=True, help="Orca bot name")
    parser.add_argument("--chat", required=True, help="Existing dedicated chat ID on the target host")
    parser.add_argument("--orca-cli", help="Absolute Orca executable visible to the scheduler")
    parser.add_argument("--create-disabled", action="store_true")
    args = parser.parse_args()
    spec = json.loads((ROOT / "schedules" / (args.schedule + ".json")).read_text(encoding="utf-8-sig"))
    where = "chat:" + args.chat
    cli = args.orca_cli or os.environ.get("ORCA_CLI_COMMAND") or (
        "orca.exe" if os.name == "nt" else "orca-ide")
    cli = shutil.which(cli) or cli
    python_command = [sys.executable, "-B", str(ROOT / spec["precheck_script"]), *spec["precheck_args"]]
    if args.schedule == "daily" and Path(cli).is_absolute():
        python_command.extend(("--orca-cli", cli))
    precheck = subprocess.list2cmdline(python_command) if os.name == "nt" else shlex.join(python_command)
    if os.name == "nt" and precheck.startswith('"'):
        # A cmd builtin keeps a quoted executable away from cmd.exe /c first-token handling.
        precheck = "call " + precheck
    prompt = (f"프로젝트 폴더 {ROOT.as_posix()} 에서 실행한다. "
              f"지침의 PYTHON은 {Path(sys.executable).as_posix()} 실행 파일로 바꾸고 경로를 인용한다. "
              f"{spec['instructions']} 파일을 UTF-8로 읽고 전체 지침을 적용한다.")
    cmd = [cli, "automations", "create", "--environment", "local", "--bot", args.bot,
           "--name", spec["name"], "--trigger", spec["trigger"], "--timezone", spec["timezone"],
           "--runs-in", where, "--results-to", spec["results_to"], "--prompt", prompt,
           "--missed-run-grace-minutes", str(spec.get("missed_run_grace_minutes", 720)),
           "--precheck", precheck, "--precheck-timeout", str(spec["timeout"]), "--disabled", "--json"]
    if args.create_disabled:
        subprocess.run([cli, "automations", "trigger-options", "--bot", args.bot,
                        "--environment", "local", "--json"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(cmd, check=True)
    else:
        print(json.dumps(cmd, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
