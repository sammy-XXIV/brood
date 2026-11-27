from __future__ import annotations

import argparse
import base64
import json
import subprocess
from pathlib import Path
from brood.secrets import scan
from brood.sprites_adapter import CLI, AdapterError

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = ("brood/", "genomes/parent_a/", "genomes/parent_b/", "scripts/check_no_secrets.sh")


def bundle(root: Path, tracked: list[str]) -> dict[str, str]:
    result = {}
    for name in tracked:
        if name.startswith(ALLOWED) and not any(part.startswith(".") or part == "__pycache__" for part in Path(name).parts):
            path = root / name
            if path.is_symlink():
                raise ValueError("symlink upload refused")
            result[name] = path.read_text(encoding="utf-8")
    return result


def deploy(cli: CLI, name: str):
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    files = bundle(ROOT, tracked)
    # No .env, host config, CLI auth, benchmark answers or runtime logs in payload.
    for content in files.values():
        from brood.genome import SECRET
        if SECRET.search(content):
            raise ValueError("credential pattern in deployment")
    sprite = cli.create(name)
    payload = base64.b64encode(json.dumps(files).encode()).decode()
    installer = "import base64,json,pathlib; root=pathlib.Path('/home/sprite/brood'); files=json.loads(base64.b64decode('" + payload + "')); [(p.parent.mkdir(parents=True,exist_ok=True),p.write_text(v)) for k,v in files.items() for p in [root/k]]"
    cli.exec(name, ["python3", "-c", installer])
    cli.api("PUT", f"/v1/sprites/{name}/services/brood", {
        "cmd": "python3", "args": ["-m", "brood.server"], "dir": "/home/sprite/brood", "needs": [], "http_port": 8080})
    # Remote scanner prints paths/count only; never dumps matching content or env.
    evidence = cli.exec(name, ["python3", "-c", "import os; os.chdir('/home/sprite/brood'); from brood.secrets import main; main()"])
    connectors = json.loads(cli.exec(name, ["curl", "--fail", "--silent", "https://api.sprites.dev/v1/gateway/list"]))
    return {"sprite": sprite, "scan": evidence, "connector_discovery": connectors,
            "status": "deployed; connector call must still be verified"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", default="sprite")
    parser.add_argument("--org")
    parser.add_argument("--name", default="brood-parent-a")
    args = parser.parse_args()
    try:
        evidence = deploy(CLI(args.cli, args.org), args.name)
        target = ROOT / ".runtime/deployment.json"
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(evidence, indent=2))
        print("Deployment recorded in .runtime/deployment.json; inspect discovered nonsecret connector URLs.")
    except (AdapterError, ValueError) as error:
        print(f"Deployment refused: {type(error).__name__}; authenticate with sprite login and verify connector access.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
