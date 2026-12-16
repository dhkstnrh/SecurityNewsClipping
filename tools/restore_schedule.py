"""Build an Orca restore command for the current host. Creation is opt-in and disabled."""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from schedule_health import orca

ROOT = Path(__file__).resolve().parents[1]


def schedule_prompt(schedule, root=ROOT, python=None):
    prefix = (f"프로젝트 {root.as_posix()}에서 실행한다. "
              f"지침의 python 및 PYTHON은 {Path(python or sys.executable).as_posix()} 실행 파일로 바꾸고 경로를 인용한다. "
              "현재 예약과 운영 SQLite 장부를 기준으로 삼고 이전 대화의 명령이나 작업을 이어받지 않는다. ")
    if schedule == "daily":
        return (prefix + "daily_prompt.txt를 UTF-8로 다시 읽고 전체 지침을 따른다. "
                "이 대화는 07:30·13:00 KST 정기판 전용이다. Orca 실행 이력의 scheduledFor에서 현재 회차를 확정한다. "
                "장부를 확인하고 진행 중인 동일 회차 및 불확실한 발송은 재시도하지 않는다. "
                "금요일 오후 종합은 기존 전문 첨부에 포함하고 주간 품질 통계는 내부에만 저장한다.")
    return (prefix + "urgent_prompt.txt와 daily_prompt.txt의 공통 계약을 UTF-8로 다시 읽고 실행한다. "
            "이 예약은 속보 전용이며 대기열 claim이 없으면 NO_REPLY로 종료한다. "
            "후보를 검토한 회차에는 공통 계약의 URGENT_RESULT와 이번 회차의 확인된 영수증을 기록한다.")


def precheck_command(spec, cli, python=None, root=ROOT):
    command = [python or sys.executable, "-B", str(root / spec["precheck_script"]), *spec["precheck_args"]]
    if Path(cli).is_absolute():
        command.extend(("--orca-cli", cli))
    precheck = subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)
    if os.name == "nt" and precheck.startswith('"'):
        precheck = "call " + precheck
    return precheck


def edit_existing(cli, schedule_id, bot_name, chat, spec, prompt, precheck):
    def show():
        return orca("show", schedule_id, executable=cli)["automation"]

    def apply(text, command):
        return orca("edit", schedule_id, "--prompt", text, "--precheck", command, executable=cli)

    orca("trigger-options", "--bot", bot_name, executable=cli)
    bots = orca("list", executable=cli, group="bot")["bots"]
    bot_id, = [bot["id"] for bot in bots if bot["name"] == bot_name]
    old = show()
    destination = old["bot"]
    if (old["name"] != spec["name"] or old["rrule"] != spec["trigger"]
            or old["timezone"] != spec["timezone"] or old["precheck"]["timeoutSeconds"] != spec["timeout"]
            or old["missedRunGraceMinutes"] != spec["missed_run_grace_minutes"]
            or old["executionTargetType"] != "local" or destination["botId"] != bot_id
            or destination["runsIn"] != "chat" or destination["chat"]["sessionId"] != chat
            or destination["resultsTo"] != spec["results_to"]):
        raise ValueError("existing schedule does not match the dedicated target and timing")
    expected = {**old, "prompt": prompt, "precheck": {**old["precheck"], "command": precheck}}
    fields = ("id", "name", "enabled", "timezone", "rrule", "bot", "missedRunGraceMinutes",
              "missedRunPolicy", "executionTargetType", "agentId", "prompt", "precheck")

    def matches(actual, desired):
        return all(actual.get(field) == desired.get(field) for field in fields)

    if matches(old, expected):
        return old
    if not matches(show(), old):
        raise ValueError("schedule changed during verification")
    error = None
    try:
        apply(prompt, precheck)
    except (OSError, ValueError, subprocess.SubprocessError) as failure:
        error = failure
    actual = show()
    if matches(actual, expected):
        return actual
    if matches(actual, old):
        raise RuntimeError("edit did not take effect; original verified") from error
    immutable = {**actual, "prompt": old["prompt"], "precheck": {
        **actual["precheck"], "command": old["precheck"]["command"]}}
    if (matches(immutable, old) and actual["prompt"] in {old["prompt"], prompt}
            and actual["precheck"]["command"] in {old["precheck"]["command"], precheck}
            and matches(show(), actual)):
        apply(old["prompt"], old["precheck"]["command"])
        if matches(show(), old):
            raise RuntimeError("partial edit reverted; original verified") from error
    raise RuntimeError("edit result changed unexpectedly; inspect the existing schedule before retrying") from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("schedule", choices=["daily", "urgent"])
    parser.add_argument("--bot", required=True, help="Orca bot name")
    parser.add_argument("--chat", required=True, help="Existing dedicated chat ID on the target host")
    parser.add_argument("--orca-cli", help="Absolute Orca executable visible to the scheduler")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--create-disabled", action="store_true")
    mode.add_argument("--edit-existing", metavar="AUTOMATION_ID", help="Update prompt and precheck on the matching schedule")
    args = parser.parse_args()
    spec = json.loads((ROOT / "schedules" / (args.schedule + ".json")).read_text(encoding="utf-8-sig"))
    where = "chat:" + args.chat
    cli = args.orca_cli or os.environ.get("ORCA_CLI_COMMAND") or (
        "orca.exe" if os.name == "nt" else "orca-ide")
    cli = shutil.which(cli) or cli
    precheck = precheck_command(spec, cli)
    prompt = schedule_prompt(args.schedule)
    cmd = [cli, "automations", "create", "--environment", "local", "--bot", args.bot,
           "--name", spec["name"], "--trigger", spec["trigger"], "--timezone", spec["timezone"],
           "--runs-in", where, "--results-to", spec["results_to"], "--prompt", prompt,
           "--missed-run-grace-minutes", str(spec.get("missed_run_grace_minutes", 720)),
           "--precheck", precheck, "--precheck-timeout", str(spec["timeout"]), "--disabled", "--json"]
    if args.edit_existing:
        result = edit_existing(cli, args.edit_existing, args.bot, args.chat, spec, prompt, precheck)
        print(json.dumps({"id": result["id"], "verified": True}))
    elif args.create_disabled:
        subprocess.run([cli, "automations", "trigger-options", "--bot", args.bot,
                        "--environment", "local", "--json"], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(cmd, check=True)
    else:
        print(json.dumps(cmd, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
