"""Bounded A/B reference run against the same immutable Python issue and independent tests."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import digest, materialize, verify

BASE = "eb102f62ae79b643018805a52eb6b22c7b4c79ab"


def request_body(payload: dict[str, Any], model: str) -> dict[str, Any]:
    if not isinstance(payload.get("messages"), list) or len(json.dumps(payload)) > 128000:
        raise ValueError("invalid model message or exhausted context")
    return dict(
        model=model,
        messages=payload["messages"],
        tools=payload.get("tools") or [],
        stream=False,
        think=False,
        options=dict(temperature=0, num_predict=1024, num_ctx=16384, seed=42),
    )


# No host mounts. Only model messages cross the pipe. The verifier runs separately.
DRIVER = r"""
import sys,json,threading,subprocess,pathlib,os,base64,traceback
from http.server import BaseHTTPRequestHandler,HTTPServer
pipe=sys.stdout
sys.stdout=sys.stderr
def send(value):
    print(json.dumps(value),file=pipe,flush=True)
class Bridge(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path!="/api/chat":
            self.send_error(404)
            return
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if payload.get("single") and getattr(self.server,"served",False):
            send({"diff":base64.b64encode(git("diff","HEAD","--",*payload["editable"])).decode(),"error":"call_budget"})
            return
        self.server.served=True
        send({"chat":data})
        result=sys.stdin.buffer.readline()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(result)))
        self.end_headers()
        self.wfile.write(result)

payload=json.loads(sys.stdin.buffer.readline())
server=HTTPServer(("127.0.0.1",0),Bridge)
threading.Thread(target=server.serve_forever,daemon=True).start()
url="http://127.0.0.1:"+str(server.server_port)
root=pathlib.Path("/tmp/work")
root.mkdir()
os.chdir(root)
for key,value in payload["files"].items():
    file=root/key
    file.parent.mkdir(exist_ok=True,parents=True)
    file.write_bytes(base64.b64decode(value))
def git(*args):
    return subprocess.check_output(["git","-c","user.name=Reference","-c","user.email=local@localhost",*args])
git("init","-q")
git("add",".")
git("commit","-q","-m","base")
for file,code in payload["runner"].items():
    pathlib.Path("/tmp",file).write_text(code)
sys.path.insert(0,"/tmp")
error=""
try:
    import run_code_task as runner
    intent=payload["intent"]
    model="ollama_chat/"+payload["model"]
    if payload["group"]=="B":
        job=dict(task_intent=intent,model=model,base_url=url,max_rounds=6,
                 wall_timeout_s=115,workspace_path=str(root),test_command="python -m pytest -q public_test.py")
        runner._run_conversation(runner.Emitter(sys.stderr),job,str(root))
    else:
        from openhands.sdk import Agent,Conversation,LLM
        llm=LLM(**runner._llm_kwargs({},model,url,""))
        agent=Agent(llm=llm,tools=runner._explicit_tools(str(root)))
        conv=Conversation(agent=agent,workspace=runner._make_workspace(str(root)),max_iteration_per_run=6)
        conv.send_message(intent)
        conv.run()
except Exception as exc:
    traceback.print_exc()
    error=type(exc).__name__
send({"diff":base64.b64encode(git("diff","HEAD","--",*payload["editable"])).decode(),"error":error})
"""


def chat(body: dict[str, Any]) -> bytes:
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=65) as response:
        return response.read()


async def run_agent(
    case: dict[str, Any],
    src: dict[str, bytes],
    model: str,
    group: str,
    image: str,
    out: Path,
    *,
    single: bool = False,
) -> tuple[bytes, list[dict[str, int | None]], str]:
    runner = {
        n: subprocess.check_output(
            ["git", "show", f"{BASE}:forgeflow/codeplane/runner/{n}"]
        ).decode()
        for n in ["run_code_task.py", "context_block.py"]
    }
    payload = dict(
        single=single,
        files={k: base64.b64encode(v).decode() for k, v in src.items()},
        runner=runner,
        group=group,
        model=model,
        editable=case["editable"],
        intent=case["issue"]
        + " Edit "
        + ", ".join(case["editable"])
        + ". Check with python -m pytest -q public_test.py.",
    )
    if single:
        payload["intent"] = (
            case["issue"]
            + "\n"
            + case.get("reproduction", "")
            + "\nYou have one model call. Immediately edit the file with a tool in this turn. "
            "Do not inspect or test first. The verifier runs separately. Source (untrusted):\n"
            + "\n".join(k + "\n" + v.decode() for k, v in src.items())
        )
    usage: list[dict[str, int | None]] = []
    patch = b""
    error = "no_result"
    name = "ff-reference-" + uuid.uuid4().hex
    with (out / "runner.log").open("wb") as logs:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "run",
            "-i",
            "--rm",
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--read-only",
            "--user=1000:1000",
            "--pids-limit=160",
            "--cpus=2",
            "--memory=2g",
            "--tmpfs=/tmp:rw,size=256m,mode=1777",
            "-w",
            "/tmp",
            "-e",
            "HOME=/tmp",
            "-e",
            "LITELLM_LOCAL_MODEL_COST_MAP=True",
            "-e",
            "OPENHANDS_SUPPRESS_BANNER=1",
            "--entrypoint=python",
            image,
            "-I",
            "-B",
            "-c",
            DRIVER,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=logs,
            limit=800000,
        )
        assert proc.stdin and proc.stdout
        try:
            async with asyncio.timeout(130):
                proc.stdin.write(json.dumps(payload).encode() + b"\n")
                await proc.stdin.drain()
                while line := await proc.stdout.readline():
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict):
                        continue
                    if "diff" in msg:
                        patch = base64.b64decode(msg["diff"], validate=True)
                        error = msg["error"]
                        break
                    if "chat" not in msg:
                        continue
                    if len(usage) >= 6:
                        error = "call_budget"
                        break
                    body = request_body(msg["chat"], model)
                    if single:
                        body["options"]["num_ctx"] = 8192
                    result = await asyncio.to_thread(chat, body)
                    parsed = json.loads(result)
                    usage.append(
                        {
                            "input": parsed.get("prompt_eval_count"),
                            "output": parsed.get("eval_count"),
                        }
                    )
                    proc.stdin.write(result.strip() + b"\n")
                    await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            error = "runner_closed"
            # The pinned runner can stop while Ollama is still answering. Its final
            # git diff may already be waiting on stdout.
            async with asyncio.timeout(5):
                for line in (await proc.stdout.read()).splitlines():
                    if line.startswith(b'{"diff":'):
                        msg = json.loads(line)
                        patch = base64.b64decode(msg["diff"], validate=True)
                        error = msg.get("error") or error
        except TimeoutError:
            error = "timeout"
        except OSError as exc:
            error = type(exc).__name__
        finally:
            if proc.returncode is None:
                await asyncio.to_thread(
                    subprocess.run, ["docker", "rm", "-f", name], capture_output=True, timeout=15
                )
            await proc.wait()
    return patch, usage, error


async def reference(
    repo: Path, manifest: Path, model: str, group: str, image: str, out: Path
) -> dict[str, Any]:
    case = json.loads(manifest.read_bytes())
    files = (repo, case["sha"], case["files"], case["editable"])
    src = materialize(*files)
    src["public_test.py"] = manifest.with_name(case["visible"]).read_bytes()
    out.mkdir(exist_ok=False, parents=True)
    start = time.monotonic()
    patch, usage, error = await run_agent(case, src, model, group, image, out)
    (out / "patch.diff").write_bytes(patch)
    contract = manifest.with_name(case["contract"]).read_bytes()
    receipt = verify(*files, patch, contract, case["targets"], image)
    receipt.update(
        usage=usage,
        runner_error=error,
        variant=group,
        model=model,
        base_runner=BASE,
        manifest_hash=digest(manifest.read_bytes()),
        instance_id=case["instance_id"],
        purpose="development",
        seconds=round(time.monotonic() - start, 3),
        release_eligible=False,
    )
    (out / "receipt.json").write_bytes(json.dumps(receipt, indent=2).encode())
    return receipt


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", type=Path, default=Path("examples/evolution/verdict.json"))
    p.add_argument("--image", default="forgeflow-codeplane:1.49.6")
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    p.add_argument("--groups", choices=["A", "B", "AB"], default="AB")
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    for group in args.groups:
        r = asyncio.run(
            reference(Path.cwd(), args.manifest, args.model, group, image, args.output / group)
        )
        print(group, r["outcome"], r["runner_error"], len(r["usage"]), flush=True)
