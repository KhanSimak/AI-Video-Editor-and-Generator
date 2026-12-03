"""ONE real LLM call: writes a storyboard with Gemini and prints it. Costs a fraction of a cent.

    export GEMINI_API_KEY=...        # optional: export CLIPFORGE_LLM_MODEL=<a model your key can use>
    python scripts/smoke_llm.py "Sunny 3-bedroom villa with a pool in Goa" real_estate
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import Brief, LLMError, get_writer, plan_scene_count  # noqa: E402
from app.presets import get_preset  # noqa: E402


def main():
    description = sys.argv[1] if len(sys.argv) > 1 else "Sunny 3-bedroom villa with a pool in Goa"
    preset = get_preset(sys.argv[2] if len(sys.argv) > 2 else "real_estate")
    writer = get_writer("gemini")
    brief = Brief(description, preset, plan_scene_count(preset, 30, 0), 30)
    try:
        out = writer.write_storyboard(brief)
    except LLMError as exc:
        sys.exit(f"FAILED: {exc}")
    print(f"model: {writer.model}\n{json.dumps(out, indent=2)}")


if __name__ == "__main__":
    main()
