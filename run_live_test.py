"""Live Gemini test script for Family Day Agent (run once Vertex AI billing is active)."""

import json

from agent import plan_day

REQUEST = (
    "Family of five with Rs 8,000 for a day in Peshawar on Wednesday. "
    "Two young children, and a grandparent who cannot walk far."
)


def main() -> None:
    result = plan_day(REQUEST)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
