"""Ask a question through the shared analysis service."""
import argparse
import json
import os

from .config import load_environment
from .service import DATASETS, VARIANTS, run, settings_from_env


def main():
    load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--variant", choices=VARIANTS, default="pipeline")
    parser.add_argument("--dataset", choices=DATASETS, default="fixture")
    args = parser.parse_args()
    settings = settings_from_env()
    if not settings.model or not os.getenv("OPENAI_API_KEY"):
        parser.error("Set OPENAI_API_KEY and LLM_MODEL locally")
    try:
        result = run(args.question, args.variant, args.dataset, settings)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
