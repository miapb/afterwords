"""Fetches the public English meetings and writes them beside what people noted down from them.

  uv run python summaries/fetch_ami.py

The AMI Meeting Corpus, https://groups.inf.ed.ac.uk/ami/corpus/, CC BY 4.0. The meetings land in
summaries/data/, which git ignores. ami.json holds the words that show a decision or task of theirs is in a
summary, by its number in AMI."""

import hashlib
import json
import re
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

import httpx

HERE = Path(__file__).parent
DATA = HERE / "data"
SOURCE = "https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip"
SHA256 = "b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d"
ID = "{http://nite.sourceforge.net/}id"
# The project manager records the meeting. The others have no names, as in the app before they get one.
MANAGER = "PM"
# AMI does not say when the meetings were. The day only decides what "tomorrow" is, which is not counted.
DAY = "2026-12-17"


def fetch(target: Path) -> None:
    if not target.is_file():
        response = httpx.get(SOURCE, timeout=300, follow_redirects=True).raise_for_status()
        target.write_bytes(response.content)
    if hashlib.sha256(target.read_bytes()).hexdigest() != SHA256:
        raise SystemExit(f"{target} is not the file it was. Remove it and try again.")


def spoken(words: ElementTree.Element, segments: ElementTree.Element) -> list[tuple[float, str]]:
    """What one person said: when each stretch began, and its words."""
    order = list(words)
    place = {word.get(ID): i for i, word in enumerate(order)}
    found = []
    for segment in segments:
        for child in segment:
            ends = re.findall(r"id\(([^)]+)\)", child.get("href", ""))
            text = ""
            for word in order[place[ends[0]] : place[ends[-1]] + 1]:
                if word.tag == "w":
                    text += (
                        (word.text or "") if word.get("punc") == "true" or not text else f" {word.text or ''}"
                    )
            if text.strip(" .,?"):
                found.append((float(segment.get("transcriber_start")), " ".join(text.split())))
    return found


def names_by_role(roles: dict[str, str]) -> dict[str, str]:
    """The name in the transcript of each role: "me" for the project manager, "Speaker N" for the others."""
    others = [role for _, role in sorted(roles.items()) if role != MANAGER]
    return {MANAGER: "me"} | {role: f"Speaker {i}" for i, role in enumerate(others, 1)}


def convert(archive: zipfile.ZipFile, name: str, answers: dict) -> tuple[str, dict]:
    """The meeting's transcript, and its facts and known answers as in the invented meetings."""

    def xml(path: str) -> ElementTree.Element:
        return ElementTree.fromstring(archive.read(path))

    observed = next(m for m in xml("corpusResources/meetings.xml") if m.get("observation") == name)
    roles = {
        s.get("nxt_agent") or s.get("{http://nite.sourceforge.net/}agent"): s.get("role") for s in observed
    }
    names = names_by_role(roles)
    lines = sorted(
        (at, names[role], text)
        for letter, role in roles.items()
        for at, text in spoken(
            xml(f"words/{name}.{letter}.words.xml"), xml(f"segments/{name}.{letter}.segments.xml")
        )
    )
    written = {
        sentence.get(ID).rsplit(".", 1)[-1]: " ".join((sentence.text or "").split())
        for part in xml(f"abstractive/{name}.abssumm.xml")
        for sentence in part
    }
    facts: dict = {"title": "Remote control project", "language": "en", "date": DAY}
    facts["decisions"] = [{"what": written[n], "match": match} for n, match in answers["decisions"].items()]
    facts["tasks"] = [{"what": written[n], "match": match} for n, match in answers["tasks"].items()]
    return "\n".join(f"{who}: {text}" for _, who, text in lines) + "\n", facts


def main() -> None:
    DATA.mkdir(exist_ok=True)
    target = DATA / SOURCE.rsplit("/", 1)[-1]
    fetch(target)
    with zipfile.ZipFile(target) as archive:
        for name, answers in json.loads((HERE / "ami.json").read_text(encoding="utf-8")).items():
            transcript, facts = convert(archive, name, answers)
            (DATA / f"{name}.txt").write_text(transcript, encoding="utf-8")
            (DATA / f"{name}.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
            print(f"{name}: {len(transcript.split())} words")


if __name__ == "__main__":
    main()
