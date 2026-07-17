from __future__ import annotations

import argparse
import errno
import json
import sys
from pathlib import Path

from . import __version__, _io
from ._logging import configure_logging, get_logger
from .executor import execute_bundle
from .orchestrator import default_out_dir, review_existing, run_plan
from .prompts import KNOWN_SOURCES, PRESETS, resolve_sources
from .skills_fetch import fetch_skills, pin_skills

_SUBCOMMANDS = {"run", "review", "execute", "fetch-skills", "pin-skills"}


_MODEL_HELP = (
    "Model to run the agent with, passed through to the agent CLI as "
    "--model. For claude: an alias like 'sonnet', 'opus', 'haiku', or a "
    "full model name. For opencode: 'provider/model', e.g. "
    "'anthropic/claude-sonnet-5'. Default: the agent's own configured model."
)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ultra-plan",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Plan agent tasks into reviewable bundles of skills, tools, MCP servers,\n"
            "and permissions.\n"
            "\n"
            "A headless planning agent (claude or opencode) researches the task inside\n"
            "a hardened sandbox (scrubbed environment, no file system or shell tools,\n"
            "restricted web fetch) and returns a bundle. ultra-plan validates it, pins\n"
            "skills to immutable commits, and opens a local review UI where you approve,\n"
            "edit, or request a re-plan before anything is executed."
        ),
        epilog=(
            "examples:\n"
            "  ultra-plan \"add dark mode to the settings page\"\n"
            "                                        # bare task = shorthand for 'run'\n"
            "  ultra-plan run \"fix flaky CI\" --model opus --sources github,web\n"
            "  ultra-plan review ./ultra-plan/fix-flaky-ci --agent claude\n"
            "  ultra-plan execute ./ultra-plan/fix-flaky-ci --model sonnet\n"
            "  ultra-plan execute ./ultra-plan/fix-flaky-ci --headless --yes --timeout 900\n"
            "  ultra-plan pin-skills ./ultra-plan/fix-flaky-ci\n"
            "\n"
            "environment:\n"
            "  ULTRA_PLAN_TIMEOUT   default subprocess timeout in seconds (see --timeout)\n"
            "  GITHUB_TOKEN/GH_TOKEN  authenticate GitHub API calls used for skill pinning\n"
            "\n"
            "Run 'ultra-plan <command> --help' for command-specific options."
        ),
    )
    p.add_argument("-v", "--version", action="version", version=f"ultra-plan {__version__}")
    verbosity = p.add_mutually_exclusive_group()
    verbosity.add_argument("-q", "--quiet", action="store_true", help="Suppress INFO logs.")
    verbosity.add_argument("--verbose", action="store_true", help="Enable DEBUG logs for ultra_plan.*")
    verbosity.add_argument("--debug", action="store_true", help="Enable DEBUG logs globally.")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    run = sub.add_parser(
        "run",
        help="Plan a task and open the review UI (default command).",
        description="Plan a task with a sandboxed agent, validate and pin the "
                    "resulting bundle, then open the local review UI. A bare "
                    "task as the first argument ('ultra-plan \"my task\"') is "
                    "shorthand for this command.",
    )
    run.add_argument("task", help="The task to plan for, in natural language.")
    agent_opts = run.add_argument_group("agent options")
    agent_opts.add_argument(
        "--agent",
        choices=["claude", "opencode"],
        default="claude",
        help="Planning agent CLI to delegate to. Default: claude.",
    )
    agent_opts.add_argument("--model", default=None, metavar="MODEL", help=_MODEL_HELP)
    agent_opts.add_argument(
        "--timeout",
        type=int,
        default=None,
        metavar="SECONDS",
        help="Planning subprocess timeout in seconds (default 1800; "
             "overridden by ULTRA_PLAN_TIMEOUT env). 0 disables.",
    )
    plan_opts = run.add_argument_group("planning options")
    plan_opts.add_argument(
        "--sources",
        default=None,
        metavar="LIST",
        help="Comma-separated discovery sources the planner researches: "
             f"{','.join(KNOWN_SOURCES)}. Default: the --preset selection.",
    )
    plan_opts.add_argument(
        "--preset",
        default="wide",
        choices=sorted(PRESETS),
        help="Source preset used when --sources is unset: 'wide' (all "
             "sources) or 'local-only' (no web research). Default: wide.",
    )
    review_opts = run.add_argument_group("output / review UI options")
    review_opts.add_argument(
        "--out",
        default=None,
        metavar="DIR",
        help="Bundle output directory. Default: ./ultra-plan/<task-slug>/.",
    )
    review_opts.add_argument(
        "--port", type=int, default=7777, help="Review UI port. Default: 7777."
    )
    review_opts.add_argument(
        "--no-browser",
        action="store_true",
        help="Don't open the review UI in a browser automatically.",
    )

    rev = sub.add_parser(
        "review",
        help="Re-open the review UI for an existing bundle.",
        description="Serve the review UI for a bundle produced by an earlier "
                    "'run', to approve or edit it again.",
    )
    rev.add_argument("dir", help="Bundle directory containing bundle.json.")
    rev.add_argument(
        "--agent",
        choices=["claude", "opencode"],
        default=None,
        help="Enable the 'Request changes' re-plan button, running this agent "
             "under the same hardened preflight as 'run'. Omit to review "
             "without re-planning (no agent needed on PATH).",
    )
    rev.add_argument(
        "--model",
        default=None,
        metavar="MODEL",
        help=_MODEL_HELP + " Only used with --agent for re-planning.",
    )
    rev.add_argument("--port", type=int, default=7777, help="Review UI port. Default: 7777.")
    rev.add_argument(
        "--no-browser",
        action="store_true",
        help="Don't open the review UI in a browser automatically.",
    )

    exe = sub.add_parser(
        "execute",
        help="Execute an approved bundle with the selected agent.",
        description="Materialize agent config from bundle.json, fetch pinned "
                    "skills, assemble the execution prompt, and launch the "
                    "agent with the reviewed tools and permissions.",
    )
    exe.add_argument("dir", help="Bundle directory containing bundle.json.")
    exe.add_argument(
        "--agent",
        choices=["claude", "opencode"],
        default="claude",
        help="Agent CLI to execute the bundle with. Default: claude.",
    )
    exe.add_argument("--model", default=None, metavar="MODEL", help=_MODEL_HELP)
    exe.add_argument(
        "--headless",
        action="store_true",
        help="Run non-interactively (no TTY): the agent prints a JSON result "
             "captured into the bundle directory. Requires --yes.",
    )
    exe.add_argument(
        "--cwd",
        default=None,
        metavar="DIR",
        help="Working directory for execution. Default: the bundle directory.",
    )
    exe.add_argument(
        "--pass-env",
        action="append",
        default=[],
        metavar="VAR",
        help="Environment variable name to pass through to the agent in addition "
             "to the scrubbed default allowlist. Repeatable.",
    )
    exe.add_argument(
        "--yes",
        action="store_true",
        help="Skip the interactive confirmation prompt. Required with --headless.",
    )
    exe.add_argument(
        "--timeout",
        type=int,
        default=None,
        metavar="SECONDS",
        help="Headless subprocess timeout in seconds (default 1800; "
             "overridden by ULTRA_PLAN_TIMEOUT env). 0 disables.",
    )
    exe.add_argument(
        "--allow-external-cwd",
        action="store_true",
        help="Allow --cwd to point outside the bundle directory. By default "
             "the working directory must be within the bundle dir to prevent "
             "accidental execution against unrelated trees.",
    )
    exe.add_argument(
        "--no-fetch-skills",
        action="store_true",
        help="Skip downloading enabled skills' bodies into the bundle's "
             "skills/ directory before execution. By default they are fetched "
             "(from GitHub) so the content can be inlined into the prompt.",
    )
    exe.add_argument(
        "--allow-unpinned",
        action="store_true",
        help="Fetch skills that were never pinned to a commit SHA by resolving "
             "their current GitHub ref, with no integrity check. By default "
             "unpinned skills are refused.",
    )
    exe.add_argument(
        "--dry-run",
        action="store_true",
        help="Materialize agent config, fetch skills, and assemble the "
             "execution prompt exactly as a real run, then print the exact "
             "agent argv and the files written (including "
             "execution-prompt.md) without prompting for confirmation or "
             "launching the agent.",
    )

    fs = sub.add_parser(
        "fetch-skills",
        help="Download enabled skills' bodies into <dir>/skills/ for inlining.",
    )
    fs.add_argument("dir", help="Bundle directory containing bundle.json.")
    fs.add_argument(
        "--force",
        action="store_true",
        help="Re-fetch even when a skill's directory already has markdown.",
    )
    fs.add_argument(
        "--allow-unpinned",
        action="store_true",
        help="Fetch skills that were never pinned to a commit SHA by resolving "
             "their current GitHub ref, with no integrity check. By default "
             "unpinned skills are refused.",
    )

    ps = sub.add_parser(
        "pin-skills",
        help="Pin unpinned GitHub skills in an existing bundle to an immutable commit SHA.",
        description="Pin every enabled GitHub skill in <dir>/bundle.json that "
                     "isn't already pinned, resolving its source_url ref to an "
                     "immutable commit SHA and recording a SHA-256 for each "
                     "*.md file, so a subsequent execute needs no "
                     "--allow-unpinned. Already-pinned skills are left "
                     "untouched. Unauthenticated GitHub API calls are rate "
                     "limited; set GITHUB_TOKEN or GH_TOKEN to make pinning "
                     "reliable.",
    )
    ps.add_argument("dir", help="Bundle directory containing bundle.json.")

    return p


def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return argv
    if argv[0] in {"-h", "--help", "-v", "--version"}:
        return argv
    if argv[0] in _SUBCOMMANDS:
        return argv
    return ["run", *argv]


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    args = parser.parse_args(_normalize_argv(raw))

    configure_logging(quiet=args.quiet, verbose=args.verbose, debug=args.debug)

    try:
        if args.command == "review":
            if args.model and not args.agent:
                get_logger(__name__).warning(
                    "--model has no effect without --agent (re-planning disabled)"
                )
            review_existing(
                Path(args.dir).resolve(),
                port=args.port,
                open_browser=not args.no_browser,
                agent=args.agent,
                model=args.model,
            )
            return 0

        if args.command == "fetch-skills":
            bundle_dir = Path(args.dir).resolve()
            bundle_file = bundle_dir / "bundle.json"
            if not bundle_file.exists():
                raise FileNotFoundError(f"No bundle.json found at {bundle_dir}")
            bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
            fetched, failed = fetch_skills(
                bundle, bundle_dir, force=args.force, allow_unpinned=args.allow_unpinned
            )
            log = get_logger(__name__)
            log.info("fetched %d skill(s); %d could not be fetched", len(fetched), len(failed))
            if failed:
                log.warning("not fetched: %s", ", ".join(failed))
            return 0

        if args.command == "pin-skills":
            bundle_dir = Path(args.dir).resolve()
            bundle_file = bundle_dir / "bundle.json"
            if not bundle_file.exists():
                raise FileNotFoundError(f"No bundle.json found at {bundle_dir}")
            bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
            pinned, unpinned = pin_skills(bundle)
            _io.atomic_write_text(bundle_file, json.dumps(bundle, indent=2))
            log = get_logger(__name__)
            if pinned:
                log.info("pinned %d skill(s) to commit SHA", len(pinned))
            if unpinned:
                log.warning(
                    "could not pin skill(s): %s (execute will require --allow-unpinned for these)",
                    ", ".join(unpinned),
                )
                return 1
            return 0

        if args.command == "execute":
            bundle_dir = Path(args.dir).resolve()
            cwd = Path(args.cwd).resolve() if args.cwd else None
            if cwd is not None and not args.allow_external_cwd:
                if not cwd.is_relative_to(bundle_dir):
                    raise RuntimeError(
                        f"--cwd {cwd} is outside bundle directory {bundle_dir}; "
                        "pass --allow-external-cwd to override"
                    )
            execute_bundle(
                bundle_dir,
                agent=args.agent,
                interactive=not args.headless,
                cwd=cwd,
                pass_env=list(args.pass_env or []),
                yes=args.yes,
                timeout=args.timeout,
                fetch_skills=not args.no_fetch_skills,
                allow_unpinned=args.allow_unpinned,
                dry_run=args.dry_run,
                model=args.model,
            )
            return 0

        sources = resolve_sources(args.sources, args.preset)
        out = Path(args.out).resolve() if args.out else default_out_dir(args.task).resolve()
        run_plan(
            args.task,
            agent=args.agent,
            sources=sources,
            out_dir=out,
            port=args.port,
            open_browser=not args.no_browser,
            model=args.model,
            timeout=args.timeout,
        )
        return 0
    except KeyboardInterrupt:
        get_logger(__name__).warning("aborted by user (SIGINT)")
        return 130
    except FileNotFoundError as e:
        # Missing CLI / missing bundle -> usage error
        if getattr(e, "errno", None) == errno.EACCES:
            print(f"error: permission denied: {e}", file=sys.stderr)
        else:
            print(f"error: {e}", file=sys.stderr)
        return 2
    except PermissionError as e:
        print(f"error: permission denied: {e}", file=sys.stderr)
        return 2
    except ValueError as e:
        # Bad option values that argparse can't validate (e.g. --sources items)
        print(f"error: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
