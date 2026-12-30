"""Check the release archives without installing or extracting them."""

import re
import stat
import tarfile
import tomllib
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path

NAME = "bleschunov-youtube-mcp"
VERSION = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
STEM = f"{NAME.replace('-', '_')}-{VERSION}"
PACKAGE = {path.name for path in Path("src/youtube_mcp").glob("*.py")} | {"py.typed"}
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|GOCSPX-|ya29\.|1//[\w-]{20,}|AIza[\w-]{35}"
    rb"|pypi-AgEI|[?&]upload_id=|[\"'](?:client_secret|refresh_token|access_token)[\"']\s*:\s*[\"']"
)


def check_file(name: str, data: bytes, expected: set[str]) -> None:
    if name not in expected:
        raise SystemExit(f"Unexpected or duplicate file: {name}")
    expected.remove(name)
    if SECRET.search(data):
        raise SystemExit(f"Possible credential in {name}")
    if name.endswith(("/METADATA", "/PKG-INFO")):
        headers = BytesHeaderParser().parsebytes(data)
        if headers.get_all("Name") != [NAME] or headers.get_all("Version") != [VERSION]:
            raise SystemExit(f"Expected {NAME} {VERSION} in {name}")


def main() -> None:
    wheel = Path(f"dist/{STEM}-py3-none-any.whl")
    sdist = Path(f"dist/{STEM}.tar.gz")
    if set(Path("dist").iterdir()) - {Path("dist/.gitignore")} != {wheel, sdist}:
        raise SystemExit(f"Expected only {wheel} and {sdist} in dist/")

    expected = {f"youtube_mcp/{file}" for file in PACKAGE}
    expected.update(
        f"{STEM}.dist-info/{file}" for file in ("METADATA", "WHEEL", "RECORD", "entry_points.txt")
    )
    with zipfile.ZipFile(wheel) as archive:
        for entry in archive.infolist():
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise SystemExit(f"Unexpected link: {entry.filename}")
            if not entry.is_dir():
                check_file(entry.filename, archive.read(entry), expected)
    if expected:
        raise SystemExit(f"Missing from wheel: {sorted(expected)}")

    expected = {f"{STEM}/src/youtube_mcp/{file}" for file in PACKAGE}
    expected.update(f"{STEM}/{file}" for file in ("PKG-INFO", "README.md", "pyproject.toml"))
    original = f"{STEM}/pyproject.toml.orig"  # uv may rewrite pyproject.toml for the sdist.
    expected.add(original)
    with tarfile.open(sdist) as source:
        for member in source:
            if member.isdir():
                continue
            if not member.isfile():
                raise SystemExit(f"Unexpected archive entry: {member.name}")
            file = source.extractfile(member)
            if file is None:
                raise SystemExit(f"Unreadable file: {member.name}")
            check_file(member.name, file.read(), expected)
    expected.discard(original)
    if expected:
        raise SystemExit(f"Missing from sdist: {sorted(expected)}")
    print(f"Checked {NAME} {VERSION} wheel and sdist")


if __name__ == "__main__":
    main()
