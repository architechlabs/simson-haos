"""Package the browser SIP integration for Home Assistant manual installation."""

import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
COMPONENT = ROOT / "custom_components" / "simson_v2"
STANDARD = ROOT.parent / "custom_components" / "simson"


def main():
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    if version != package["version"]:
        raise ValueError("The Home Assistant and npm package versions must match")
    standard_version = json.loads((STANDARD / "manifest.json").read_text(encoding="utf-8"))["version"]
    for filename, constant in (("frontend.py", "CARD_VERSION"), ("www/simson-card.js", "const VERSION")):
        source = (STANDARD / filename).read_text(encoding="utf-8")
        if not re.search(rf'^{constant} = "{re.escape(standard_version)}";?$', source, re.MULTILINE):
            raise ValueError(f"{filename} must use the Simson manifest version {standard_version}")

    dist = ROOT.parent / "dist"
    dist.mkdir(exist_ok=True)
    path = dist / f"simson-v2-home-assistant-{version}.zip"
    files = (
        *COMPONENT.glob("*.py"), *COMPONENT.glob("*.json"), *COMPONENT.glob("*.yaml"),
        *COMPONENT.glob("translations/*.json"), *COMPONENT.glob("brand/*.png"),
        *COMPONENT.glob("www/*.js"), *COMPONENT.glob("www/chunks/*.js"),
        *COMPONENT.glob("www/brand/*.png"), COMPONENT / "www" / "SIPJS-LICENSE.txt",
        *ROOT.glob("example-*.yaml"), *ROOT.glob("contracts/*.yaml"),
        ROOT / "INSTALL.md", ROOT / "BROWSER-SIP.md",
    )
    required = (
        COMPONENT / "brand" / "icon.png", COMPONENT / "brand" / "logo.png",
        COMPONENT / "www" / "simson-call-card.js", COMPONENT / "www" / "chunks" / "browser-phone.js",
        COMPONENT / "www" / "chunks" / "card-editor.js",
    )
    if not all(asset in files for asset in required):
        raise FileNotFoundError("Build the card and supply the Simson brand assets before packaging")
    with ZipFile(path, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(files):
            archive.write(file, file.relative_to(ROOT).as_posix())
    print(path)

    combined = dist / f"simson-home-assistant-{standard_version}-companion-{version}.zip"
    standard_files = [
        file for file in STANDARD.rglob("*")
        if file.is_file() and file.suffix in {".py", ".json", ".yaml", ".js", ".png", ".txt"}
        and not any(part.startswith(".") or part == "__pycache__" for part in file.relative_to(STANDARD).parts)
    ]
    with ZipFile(combined, "w", ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(standard_files):
            archive.write(file, file.relative_to(ROOT.parent).as_posix())
        for file in sorted(files):
            archive.write(file, file.relative_to(ROOT).as_posix())
    print(combined)


if __name__ == "__main__":
    main()
