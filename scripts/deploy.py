from __future__ import annotations

import argparse
import base64
import json
import subprocess
from pathlib import Path
from brood.secrets import scan
from brood.sprites_adapter import CLI, AdapterError, connector_url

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


def deploy(cli: CLI, name: str, *, model="openai/gpt-4.1-mini",rate=4.0):
    tracked = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).splitlines()
    files = bundle(ROOT, tracked)
    # No .env, host config, CLI auth, benchmark answers or runtime logs in payload.
    for content in files.values():
        from brood.genome import SECRET
        if SECRET.search(content):
            raise ValueError("credential pattern in deployment")
    try:
        sprite=cli.get(name)
        # Only reuse a resource this deployment script previously recorded.
        evidence_path=ROOT/".runtime/deployment.json"
        if not evidence_path.exists() or json.loads(evidence_path.read_text()).get("sprite",{}).get("id")!=sprite.get("id"):
            raise AdapterError("existing Sprite ownership unverified")
    except AdapterError:
        sprite = cli.create(name, labels=("brood-model",))
    cli.install_files(name,files)
    cli.api("PUT", f"/v1/sprites/{name}/services/brood", {
        "cmd": "python3", "args": ["-m", "brood.server"], "dir": "/home/sprite/brood", "needs": [], "http_port": 8080})
    # Remote scanner prints paths/count only; never dumps matching content or env.
    evidence = cli.exec(name, ["python3", "-c", "import os; os.chdir('/home/sprite/brood'); from brood.secrets import main; main()"])
    connectors = json.loads(cli.exec(name, ["curl", "--fail", "--silent", "https://api.sprites.dev/v1/gateway/list"]))
    result={"sprite": sprite, "scan": evidence, "connector_discovery": connectors,
            "status": "deployed; connector call must still be verified"}
    try:
        gateway=connector_url(connectors,"openrouter")
        result["model_smoke"]=cli.connector_smoke(name,gateway,model,rate)
        result["status"]="one agent deployed; OpenRouter connector smoke verified; live workflow not yet verified"
    except AdapterError:
        result["connector_blocker"]="Enable one OpenRouter connector in the Fly dashboard and allow the brood- Sprite name prefix. No key belongs in the Sprite."
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", default="sprite")
    parser.add_argument("--org")
    parser.add_argument("--name", default="brood-parent-a")
    parser.add_argument("--model",default="openai/gpt-4.1-mini")
    parser.add_argument("--max-rate",type=float,default=4.0)
    args = parser.parse_args()
    try:
        evidence = deploy(CLI(args.cli, args.org), args.name,model=args.model,rate=args.max_rate)
        target = ROOT / ".runtime/deployment.json"
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(evidence, indent=2))
        print("Deployment recorded in .runtime/deployment.json; inspect discovered nonsecret connector URLs.")
    except (AdapterError, ValueError) as error:
        print(f"Deployment refused: {type(error).__name__}; authenticate with sprite login and verify connector access.")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
