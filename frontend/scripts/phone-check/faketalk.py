"""A stand-in for the door's /talk socket and its health and model routes, for talk.mjs.
Sends hai-surface's frames: a snapshot with two messages and a pending approval, a talk list, a
streamed reply with a tool call to a chat frame, the approval resolved once the page answers it, and a new
approval to every open socket on a GET of /push-approval (the notification check). Every frame the page sends is appended to the log.
Usage: faketalk.py <port> <log>   (EvolveJarvis/.venv has websockets)"""
import asyncio, json, sys, time
from websockets.asyncio.server import serve
from websockets.http11 import Response
from websockets.datastructures import Headers

PORT, LOG = int(sys.argv[1]), sys.argv[2]
T = "session-fake"
seq = 0
SOCKETS = set()
PUSHED = []

def ev(type_, **kw):
    global seq
    seq += 1
    return json.dumps({"type": type_, "threadId": T, "timestamp": time.time(), "seq": seq, **kw})

def custom(name, value):
    return ev("CUSTOM", name=name, value=value)

TALKS = {"current": "t-now", "talks": [
    {"id": "t-now", "title": "Plan the week", "updated": "", "count": 2},
    {"id": "t-old", "title": "Old talk about trains", "updated": "2026-11-01T10:00:00", "count": 6}]}

def http(connection, request):
    if request.path == "/talk":
        return None
    if request.path == "/push-approval":
        PUSHED.append(f"p{len(PUSHED) + 1}")
        for ws in SOCKETS:
            asyncio.ensure_future(ws.send(ev("ACTIVITY_SNAPSHOT", messageId=f"approval-{PUSHED[-1]}", activityType="approval",
                content={"status": "pending", "approval_id": PUSHED[-1], "payload": {"tool": "shell_exec", "agent": "coder"}})))
    body = json.dumps({"status": "ok", "object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "door"}]}).encode()
    return Response(200, "OK", Headers({"Content-Type": "application/json", "Access-Control-Allow-Origin": "*",
                                         "Access-Control-Allow-Headers": "*", "Content-Length": str(len(body))}), body)

async def handler(ws):
    SOCKETS.add(ws)
    await ws.send(ev("STATE_SNAPSHOT", snapshot={"avatar": {"mode": "idle"}, "impaired": {}, "activity": {
        "approval-a1": {"activityType": "approval", "status": "pending", "approval_id": "a1",
                        "payload": {"tool": "code", "agent": "surface",
                                    "arguments": {"task": "list the TODOs in README"}}}}}))
    await ws.send(ev("MESSAGES_SNAPSHOT", messages=[
        {"id": "m1", "role": "user", "content": "What is on my plate today?"},
        {"id": "m2", "role": "assistant", "content": "Two meetings and the **Talk** page review."}]))
    async for raw in ws:
        with open(LOG, "a") as log:
            log.write(raw + "\n")
        frame = json.loads(raw)
        if frame.get("type") == "approval":
            done = {"approval_id": frame["id"], "decision": frame["decision"]}
            await ws.send(custom("approval.resolved", done))
            await ws.send(ev("ACTIVITY_SNAPSHOT", messageId=f"approval-{frame['id']}",
                             activityType="approval", content={"status": frame["decision"], **done}))
        elif frame.get("type") == "talk.list":
            await ws.send(custom("talk.list", TALKS))
        elif frame.get("type") == "chat":
            await ws.send(ev("STATE_DELTA", delta=[{"op": "add", "path": "/chat_turn", "value": True}]))
            await ws.send(ev("TEXT_MESSAGE_START", messageId="u3", role="user"))
            await ws.send(ev("TEXT_MESSAGE_CONTENT", messageId="u3", delta=frame["messages"][-1]["content"]))
            await ws.send(ev("TEXT_MESSAGE_END", messageId="u3"))
            await ws.send(ev("TEXT_MESSAGE_START", messageId="a4", role="assistant"))
            await ws.send(ev("TOOL_CALL_START", toolCallId="c1", toolCallName="clock"))
            await ws.send(ev("TOOL_CALL_ARGS", toolCallId="c1", delta='{"zone": "local"}'))
            await ws.send(ev("TOOL_CALL_RESULT", toolCallId="c1", content="10:00"))
            for word in "It is ten o'clock, and the cockpit heard you.".split(" "):
                await ws.send(ev("TEXT_MESSAGE_CONTENT", messageId="a4", delta=word + " "))
                await asyncio.sleep(0.05)
            await ws.send(ev("TEXT_MESSAGE_END", messageId="a4"))
            await ws.send(ev("STATE_DELTA", delta=[{"op": "add", "path": "/chat_turn", "value": False}]))

async def main():
    async with serve(handler, "127.0.0.1", PORT, process_request=http):
        await asyncio.Future()

asyncio.run(main())
