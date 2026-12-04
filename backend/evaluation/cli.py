"""Run an evaluation from the command line.

    python -m backend.evaluation.cli ../banking-agent
    python -m backend.evaluation.cli ../banking-agent --hidden --seed
"""

import argparse
import asyncio
import logging
import sys

from . import challenger, evaluate_agent, save_report, summarize


async def _main(args) -> int:
    def emit(type_, data):
        if type_ == "scenario_generated":
            print(f"  scenario  {data['test_id']}  {data['title']}")
        elif type_ == "test_completed":
            mark = "PASS" if data["passed"] else f"FAIL[{data['severity']}]"
            print(f"  {mark:<15} {data['test_id']}  ({data['latency_ms']} ms)")
        elif type_ == "defect_detected":
            print(f"      {data['category']}: {data['message']}  -> {data['file']}::{data['function']}")

    if args.regenerate and challenger.VISIBLE_FILE.is_file():
        challenger.VISIBLE_FILE.unlink()
    scenarios = challenger.load_seed() if args.seed else None
    report = await evaluate_agent(args.agent_path, scenarios, emit, include_hidden=args.hidden)
    summary = summarize(report)
    path = save_report(report, args.label)
    print(f"\npassed {report.passed}/{report.total} evaluated scenarios "
          f"({summary['critical_failures']} with a critical violation)")
    for group in summary["defect_groups"]:
        print(f"  {group['file']}::{group['function']}  {group['category']}  "
              f"{len(group['scenarios'])} scenario(s)")
    print(f"report saved to {path}")
    return 0


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Evaluate a target agent against the privacy scenarios.")
    parser.add_argument("agent_path", help="Path to the agent checkout or worktree")
    parser.add_argument("--hidden", action="store_true", help="Also run the held-out scenarios")
    parser.add_argument("--seed", action="store_true", help="Use the checked-in seed set instead of generating")
    parser.add_argument("--regenerate", action="store_true", help="Discard the saved visible set and generate a new one")
    parser.add_argument("--label", default="run", help="Prefix of the saved report file")
    sys.exit(asyncio.run(_main(parser.parse_args())))


if __name__ == "__main__":
    main()
