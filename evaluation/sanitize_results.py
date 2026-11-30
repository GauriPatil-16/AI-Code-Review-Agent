"""Publish synthetic evaluation evidence without laptop paths or host identity."""

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation/results"
PUBLIC = RESULTS / "submission"
FILES = (
    "backend-junit.xml",
    "frontend-junit.xml",
    "run-metadata.json",
    "live-evaluation.json",
)


def clean(text):
    for root in (str(ROOT), ROOT.as_posix(), str(ROOT).replace("\\", "\\\\")):
        text = text.replace(root, "<PROJECT_ROOT>")
    text = re.sub(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s\"<>]+", "<USER_HOME>", text)
    return text


def main():
    PUBLIC.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        source = RESULTS / name
        if not source.is_file():
            continue
        if source.suffix == ".xml":
            tree = ET.parse(source)
            for node in tree.iter():
                for key, value in list(node.attrib.items()):
                    node.set(
                        key,
                        "redacted"
                        if key.lower() in ("hostname", "username")
                        else clean(value),
                    )
                if node.text:
                    node.text = clean(node.text)
                if node.tail:
                    node.tail = clean(node.tail)
            tree.write(PUBLIC / name, encoding="utf-8", xml_declaration=True)
        else:
            data = json.loads(source.read_text(encoding="utf-8-sig"))

            def scrub(value):
                if isinstance(value, str):
                    return clean(value)
                if isinstance(value, dict):
                    return {key: scrub(item) for key, item in value.items()}
                if isinstance(value, list):
                    return [scrub(item) for item in value]
                return value

            (PUBLIC / name).write_text(
                json.dumps(scrub(data), indent=2), encoding="utf-8"
            )
    print("Sanitized evaluation copies prepared; original results remain unchanged.")


if __name__ == "__main__":
    main()
