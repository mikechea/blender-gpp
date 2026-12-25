from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp import StdioServerParameters

from blender_gpp.asset_request import Settings, request_asset
from blender_gpp.models import DEFAULT_MODEL, load_role_models


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blender-gpp", description="Turn a prompt into a low-poly 3D asset.")
    parser.add_argument("prompt")
    parser.add_argument("--run-root", type=Path, default=Settings.run_root, help="where run folders go")
    parser.add_argument("--max-tool-calls", type=int, default=Settings.max_tool_calls, help="builder tool calls per iteration")
    parser.add_argument("--max-iterations", type=int, default=Settings.max_iterations, help="maximum critique-and-patch iterations")
    parser.add_argument("--max-spend", type=float, default=Settings.max_spend, help="maximum spend in USD before stopping")
    parser.add_argument("--threshold", type=float, default=Settings.threshold, help="critic score required to converge")
    parser.add_argument("--planner-model", default=DEFAULT_MODEL, help="provider:model")
    parser.add_argument("--builder-model", default=DEFAULT_MODEL, help="provider:model")
    parser.add_argument("--critic-model", default=DEFAULT_MODEL, help="provider:model")
    args = parser.parse_args(argv)

    load_dotenv()
    models = load_role_models(args.planner_model, args.builder_model, args.critic_model)
    settings = Settings(
        run_root=args.run_root,
        max_tool_calls=args.max_tool_calls,
        max_iterations=args.max_iterations,
        max_spend=args.max_spend,
        threshold=args.threshold,
    )
    server = StdioServerParameters(command=sys.executable, args=["-m", "blender_gpp.server"])
    result = asyncio.run(request_asset(args.prompt, settings, models, server))

    if result.best_score is not None and result.scores and result.best_iteration != len(result.scores):
        final_score = f"{result.best_score:g} (best, iter {result.best_iteration}; last {result.scores[-1]:g})"
    elif result.scores:
        final_score = f"{result.scores[-1]:g}"
    else:
        final_score = "-"
    first_score = f"{result.first_score:g}" if result.first_score is not None else "-"
    print(f"run folder:  {result.run_folder}")
    print(f"stop reason: {result.stop_reason}")
    print(f"first pass:  {result.first_glb or '-'}  score {first_score}")
    print(f"first views: {result.first_views or '-'}")
    print(f"final asset: {result.final_glb or '-'}  score {final_score}")
    print(f"final views: {result.final_views or '-'}")
    print(f"score:       {final_score}")
    print(f"spend:       ${result.spend:.4f}")
    print(f"asset:       {result.asset_path or '-'}")
    print(f"tool calls:  {result.tool_calls} ({result.tool_errors} errors)")
    if result.error:
        print(f"error:       {result.error}")
    return 1 if result.stop_reason == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
