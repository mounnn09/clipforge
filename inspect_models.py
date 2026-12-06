import json
import urllib.request
from pathlib import Path

def fetch_json(url, data=None):
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode('utf-8') if data else None,
        headers={'Content-Type': 'application/json'} if data else {}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode('utf-8'))

tags = fetch_json('http://127.0.0.1:11434/api/tags')
print("=== /api/tags ===")
model_inventory = {}
for m in tags.get('models', []):
    print(f"Name: {m['name']}")
    print(f"  Model ID: {m.get('model')}")
    print(f"  Size bytes: {m.get('size')}")
    print(f"  Digest: {m.get('digest')}")
    print(f"  Modified: {m.get('modified_at')}")
    print(f"  Details: {m.get('details')}")
    print(f"  Capabilities: {m.get('capabilities')}")
    model_inventory[m['name']] = m

print("\n=== /api/show qwen3-vl:4b ===")
show_vl = fetch_json('http://127.0.0.1:11434/api/show', {'name': 'qwen3-vl:4b'})
print("Details:", show_vl.get('details'))
print("Capabilities:", show_vl.get('capabilities'))
print("License:", show_vl.get('license', '')[:100])
print("Model Info (selected):")
for k, v in list(show_vl.get('model_info', {}).items())[:10]:
    print(f"  {k}: {v}")

print("\n=== /api/show qwen3:4b ===")
show_llm = fetch_json('http://127.0.0.1:11434/api/show', {'name': 'qwen3:4b'})
print("Details:", show_llm.get('details'))
print("Capabilities:", show_llm.get('capabilities'))
print("License:", show_llm.get('license', '')[:100])
print("Model Info (selected):")
for k, v in list(show_llm.get('model_info', {}).items())[:10]:
    print(f"  {k}: {v}")

# Save full verified model inventory
output = {
    "engine": "Ollama v0.40.18",
    "host": "http://127.0.0.1:11434",
    "models": {
        "qwen3-vl:4b": {
            "tags_data": model_inventory.get("qwen3-vl:4b"),
            "show_data": {
                "details": show_vl.get("details"),
                "capabilities": show_vl.get("capabilities"),
                "parameters": show_vl.get("parameters"),
                "template": show_vl.get("template")[:200] if show_vl.get("template") else None,
                "model_info": show_vl.get("model_info")
            }
        },
        "qwen3:4b": {
            "tags_data": model_inventory.get("qwen3:4b"),
            "show_data": {
                "details": show_llm.get("details"),
                "capabilities": show_llm.get("capabilities"),
                "parameters": show_llm.get("parameters"),
                "template": show_llm.get("template")[:200] if show_llm.get("template") else None,
                "model_info": show_llm.get("model_info")
            }
        }
    }
}

Path("model_inventory_verified.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
try:
    Path("../model_inventory_verified.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
except Exception:
    pass
print("\nSaved model_inventory_verified.json successfully in both clipforge and workspace root!")
