"""A stand-in for the door's /talk socket and its health and model routes, for talk.mjs.
Sends hai-surface's frames: a snapshot with two messages and a pending approval, a talk list, a
streamed reply (text, a tool call, more text) to a chat frame, a talk opened during it coming
back as a view to read and the live thread resent right after (a resync), a talk deleted, the last question edited (`chat.regenerate`: dropped with its answer, then asked again), the approval resolved once the page answers it, a new
approval to every open socket on a GET of /push-approval (the notification check), and every open
socket cut without a close on a GET of /drop (what a phone sees when Android or the network drops
its link in the background; a reply in flight goes on, as hai-surface's does), or left open but silent both ways on a GET of /stall (a link that died with no reset: the phone changed network while it slept). Every frame the page sends is appended to the log.
Usage: faketalk.py <port> <log> [seconds before the tool call]   (EvolveJarvis/.venv has websockets)"""
import asyncio, json, sys, time
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response
from websockets.datastructures import Headers

PORT, LOG = int(sys.argv[1]), sys.argv[2]
T = "session-fake"
seq = 0
SOCKETS = set()
STALLED = set()  # sockets left open but never written to or read: a link that died with no reset
PUSHED = []
RUN = int(time.time())
LIVE = [{"id": "m1", "role": "user", "content": "What is on my plate today?"},
        {"id": "m2", "role": "assistant", "content": "Two meetings and the **Talk** page review."}]
TURN = []  # the reply streaming, if any
SLOW = float(sys.argv[3]) if len(sys.argv) > 3 else 0.4  # seconds between the first text and the tool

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
    if request.path == "/drop":
        for ws in list(SOCKETS):
            ws.transport.abort()
    if request.path == "/stall":
        STALLED.update(SOCKETS)
    if request.path == "/push-approval":
        PUSHED.append(f"p{len(PUSHED) + 1}-{RUN}")  # unique per run: the app notifies an id once
        # How many sockets are still open says whether a backgrounded app kept its link.
        with open(LOG, "a") as log:
            log.write(json.dumps({"pushed": PUSHED[-1], "sockets": len(SOCKETS)}) + "\n")
        for ws in SOCKETS:
            asyncio.ensure_future(ws.send(ev("ACTIVITY_SNAPSHOT", messageId=f"approval-{PUSHED[-1]}", activityType="approval",
                content={"status": "pending", "approval_id": PUSHED[-1], "payload": {"tool": "web_search", "agent": "jarvis", "taint": "chat, pii",
                                                        "arguments": "{'query': 'flights to Lisbon in March', 'max_results': 5}"}})))
    body = json.dumps({"status": "ok", "object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "door"}]}).encode()
    return Response(200, "OK", Headers({"Content-Type": "application/json", "Access-Control-Allow-Origin": "*",
                                         "Access-Control-Allow-Headers": "*", "Content-Length": str(len(body))}), body)

async def handler(ws):
    SOCKETS.add(ws)
    try:
        await talk(ws)
    finally:
        SOCKETS.discard(ws)

async def talk(ws):
    await ws.send(ev("STATE_SNAPSHOT", snapshot={"avatar": {"mode": "idle"}, "impaired": {}, "activity": {
        "approval-a1": {"activityType": "approval", "status": "pending", "approval_id": "a1",
                        "payload": {"tool": "code", "agent": "surface",
                                    "arguments": {"task": "list the TODOs in README"}}}}}))
    await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
    async for raw in ws:
        with open(LOG, "a") as log:
            log.write(raw + "\n")
        frame = json.loads(raw)
        if ws in STALLED:
            continue
        if frame.get("type") == "approval":
            done = {"approval_id": frame["id"], "decision": frame["decision"]}
            await ws.send(custom("approval.resolved", done))
            await ws.send(ev("ACTIVITY_SNAPSHOT", messageId=f"approval-{frame['id']}",
                             activityType="approval", content={"status": frame["decision"], **done}))
        elif frame.get("type") == "talk.list":
            await ws.send(custom("talk.list", TALKS))
        elif frame.get("type") == "talk.open":
            # hai-surface's switch_talk: during an answer the talk comes back to read, not live.
            opened = {"id": frame["id"], "messages": [
                {"id": "o1", "role": "user", "content": "When does the train leave?"},
                {"id": "o2", "role": "assistant", "content": "At 9:12 from platform 4."}]}
            if TURN:
                await ws.send(custom("talk.list", {**TALKS, "view": opened}))
                # What hai-surface sends a client that fell 256 frames behind, or one that reconnects.
                await asyncio.sleep(0.3)
                await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
            else:
                TALKS["current"] = frame["id"]
                LIVE[:] = opened["messages"]
                await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
                await ws.send(custom("talk.list", TALKS))
        elif frame.get("type") == "talk.delete":
            if frame.get("id") == TALKS["current"]:
                await ws.send(custom("talk.list", {"error": "the talk on screen cannot be deleted; open another one first"}))
            else:
                TALKS["talks"] = [t for t in TALKS["talks"] if t["id"] != frame.get("id")]
                await ws.send(custom("talk.list", TALKS))
        elif frame.get("type") == "chat":
            TURN.append(asyncio.ensure_future(reply(ws, frame)))
        elif frame.get("type") == "chat.regenerate":
            # hai-surface's on_chat_regenerate: back to before the last question, then ask again.
            asked = [i for i, m in enumerate(LIVE) if m["role"] == "user"]
            del LIVE[asked[-1]:]
            await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
            TURN.append(asyncio.ensure_future(reply(ws, frame)))

async def reply(ws, frame):
    """Text, a tool call, more text: the live order of a turn that calls a tool mid-answer. Slow
    enough (SLOW before the tool) for talk-turn.mjs to open another talk while it streams. LIVE
    follows along, the way state.py's snapshot carries the reply in flight with its tools' `at`."""
    n = len(LIVE)
    user, mine = f"u{n}", f"a{n + 1}"
    said = {"id": mine, "role": "assistant", "content": "", "tools": [], "open": True}
    LIVE.append({"id": user, "role": "user", "content": frame["messages"][-1]["content"]})
    LIVE.append(said)

    async def send(frame):
        # To every open socket, as hai-surface broadcasts: a socket cut mid-answer does not stop
        # the turn, and one opened since gets the rest live after LIVE's snapshot.
        for other in list(SOCKETS - STALLED):
            try:
                await other.send(frame)
            except ConnectionClosed:
                pass

    async def text(delta):
        said["content"] += delta
        await send(ev("TEXT_MESSAGE_CONTENT", messageId=mine, delta=delta))

    await send(ev("STATE_DELTA", delta=[{"op": "add", "path": "/chat_turn", "value": True}]))
    await send(ev("TEXT_MESSAGE_START", messageId=user, role="user"))
    await send(ev("TEXT_MESSAGE_CONTENT", messageId=user, delta=LIVE[n]["content"]))
    await send(ev("TEXT_MESSAGE_END", messageId=user))
    await send(ev("TEXT_MESSAGE_START", messageId=mine, role="assistant"))
    await text("One moment, let me look. ")
    await asyncio.sleep(SLOW)
    said["tools"].append({"id": f"c{n}", "name": "clock", "args": '{"zone": "local"}', "result": "10:00",
                          "at": len(said["content"])})
    await send(ev("TOOL_CALL_START", toolCallId=f"c{n}", toolCallName="clock"))
    await send(ev("TOOL_CALL_ARGS", toolCallId=f"c{n}", delta='{"zone": "local"}'))
    await send(ev("TOOL_CALL_RESULT", toolCallId=f"c{n}", content="10:00"))
    for word in "It is ten o'clock, and the cockpit heard you.".split(" "):
        await text(word + " ")
        await asyncio.sleep(SLOW / 8)
    said["open"] = False
    await send(ev("TEXT_MESSAGE_END", messageId=mine))
    await send(ev("STATE_DELTA", delta=[{"op": "add", "path": "/chat_turn", "value": False}]))
    TURN.clear()

async def main():
    async with serve(handler, "127.0.0.1", PORT, process_request=http):
        await asyncio.Future()

asyncio.run(main())
