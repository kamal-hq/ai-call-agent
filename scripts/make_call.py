"""CLI utility to trigger an outbound Twilio call connected to the voice agent."""

from __future__ import annotations

import argparse

from app.config import Settings
from app.outbound import place_call


def main() -> None:
    parser = argparse.ArgumentParser(description="Place an outbound call using the AI Call Agent.")
    parser.add_argument("to", help="Destination phone number in E.164 format, e.g. +15551234567")
    args = parser.parse_args()

    settings = Settings.from_env()
    sid = place_call(settings, args.to)
    print(f"Outbound call initiated. SID: {sid}")


if __name__ == "__main__":
    main()
