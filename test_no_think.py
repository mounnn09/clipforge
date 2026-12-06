import urllib.request
import json
import time

req = urllib.request.Request(
    "http://127.0.0.1:11434/api/chat",
    data=json.dumps({
        "model": "qwen3:4b",
        "messages": [{"role": "user", "content": "/no_think Respond with exactly: {\"message\": \"instant\"}"}],
        "stream": False,
        "format": "json"
    }).encode("utf-8"),
    headers={"Content-Type": "application/json"}
)
t0 = time.time()
with urllib.request.urlopen(req, timeout=30) as resp:
    data = json.loads(resp.read().decode("utf-8"))
    msg = data.get("message", {}).get("content", "")
    print(f"Time: {time.time()-t0:.2f}s")
    print("Content:", repr(msg))
    print("Eval count:", data.get("eval_count"))
