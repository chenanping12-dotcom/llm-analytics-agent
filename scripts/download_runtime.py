"""Download pinned public inference artifacts into this project only."""
import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = {
    "llama-b11429-bin-win-cpu-x64.zip": "https://github.com/ggml-org/llama.cpp/releases/download/b11429/llama-b11429-bin-win-cpu-x64.zip",
    "qwen2.5-1.5b-instruct-q4_k_m.gguf": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf?download=true",
}

def main():
    import zipfile
    directory = ROOT / "runtime"
    directory.mkdir(exist_ok=True)
    manifest = {}
    for name, url in ARTIFACTS.items():
        path = directory / name
        digest = hashlib.sha256()
        request = urllib.request.Request(url, headers={"User-Agent": "LLM-Analytics-Intern-Project"})
        with urllib.request.urlopen(request, timeout=60) as response, path.open("wb") as target:
            size = 0
            while data := response.read(1024 * 1024):
                target.write(data)
                digest.update(data)
                size += len(data)
        manifest[name] = {"source": url, "bytes": size, "sha256": digest.hexdigest()}
        print(f"Downloaded {name}: {size} bytes", flush=True)
    with zipfile.ZipFile(directory / "llama-b11429-bin-win-cpu-x64.zip") as archive:
        archive.extractall(directory / "llama.cpp")
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
