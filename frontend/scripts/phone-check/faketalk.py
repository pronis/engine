"""A stand-in for the door's /talk socket and its health and model routes, for talk.mjs.
Sends surface's frames: a snapshot with two messages and a pending approval, a talk list, a
streamed reply (text, a tool call, more text) to a chat frame, a talk opened during it coming
back as a view to read and the live thread resent right after (a resync), a talk deleted, the last question edited (`chat.regenerate`: dropped with its answer, then asked again), the approval resolved once the page answers it, a new
approval to every open socket on a GET of /push-approval (the notification check), and every open
socket cut without a close on a GET of /drop (what a phone sees when Android or the network drops
its link in the background; a reply in flight goes on, as surface's does), or left open but silent both ways on a GET of /stall (a link that died with no reset: the phone changed network while it slept). Every frame the page sends is appended to the log.
With JARVIS=<seconds per step> in the environment, a talk in a chat room is written by an @jarvis turn: its row is `answering` with `steps` rising (a talk.list to every socket on each), a talk.open of it comes back as a view with the tool calls made so far, and `chat.stop` naming it ends the turn.
The Events and news page's kinds (`prospects.suggestions`, `prospects.answer`, `prospects.news`, `prospects.star`) are answered as surface does with the prospects addon on; PROSPECTS=old answers as an addon without feedback, stars and news ranges does, PROSPECTS=off refuses them as a box without the addon does, PROSPECTS=drop leaves them unanswered as an older door does, and PROSPECTS_SLOW=<seconds> holds each answer that long.
Usage: faketalk.py <port> <log> [seconds before the tool call]   (EvolveJarvis/.venv has websockets)"""
import asyncio, json, os, sys, time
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

# The prospects addon's store as `store.read` hands it out (ids folded in, a calendar clash added).
SUGGESTIONS = {
    "e1": {"title": "Open-source security meetup", "url": "https://events.example/oss-security", "date": "2999-01-08",
           "start": "19:00", "end": "21:30", "where": "Community hall, 2nd floor", "cost": "free",
           "category": "security", "score": 9, "why": "A talk on supply-chain attacks, the subject your notes come back to most.",
           "status": "pending", "clash": "Dentist"},
    "e2": {"title": "Small-venue jazz trio", "url": "https://events.example/jazz", "date": "2999-01-09", "start": "20:30",
           "end": None, "where": "Le Studio", "cost": "12 EUR", "deadline": "2999-01-07", "category": "music", "score": 7,
           "why": "Live music in a room of about forty seats, the size you said you prefer.", "status": "pending"},
    "e3": {"title": "Board game night", "url": "https://events.example/games", "date": "2999-01-12", "start": "18:00",
           "end": None, "where": "Café des Jeux", "cost": "", "category": "social", "score": 6,
           "why": "A regular evening open to newcomers.", "status": "accepted"},
}
NEWS = {"items": [], "total": 3, "feeds": [], "drawer": {"day": "2999-01-05", "today": True, "items": [
    {"url": "https://news.example/patch", "title": "A widely used compression library ships a fix for a remote crash",
     "feed": "https://www.securityweekly.example/rss", "published": "2999-01-05T07:40:00Z", "graded": "2999-01-05",
     "score": 9, "why": "The library is in two of the projects you follow.", "kept": True, "same_as": ""},
    {"url": "https://news.example/transit", "title": "Night trams return on three lines from February",
     "feed": "https://city.example/feed", "published": "2999-01-05T06:10:00Z", "graded": "2999-01-05",
     "score": 7, "why": "Your evenings out end after the last bus.", "kept": True, "same_as": ""},
]}}

STARS = set()
OLDER = [{"url": f"https://news.example/older-{i}", "title": t, "feed": "https://news.example/rss", "published": f"2998-12-{d:02}T08:00:00Z",
          "score": s, "why": w} for i, (t, d, s, w) in enumerate([
    ("A kernel flaw lets a local user become root on most Linux distributions", 31, 10, "In use: Linux. Patch the laptop and the server this week."),
    ("A password manager publishes its yearly audit", 29, 7, "You star reports that show their method."),
    ("How a small team moved its builds off a shared runner", 12, 6, "Close to your own build setup.")])]

def prospects_news(span):
    """`panel.news`: the part `span` names, by score."""
    day = NEWS["drawer"]["items"]
    shown = {"day": day, "week": day + OLDER[:2], "month": day + OLDER, "starred": [i for i in day + OLDER if i["url"] in STARS]}[span]
    return {"drawer": {"day": "2999-01-05" if span == "day" else "", "today": span == "day", "range": span,
                       "items": [{**i, "starred": i["url"] in STARS} for i in sorted(shown, key=lambda i: -i["score"])]}}

def prospects_read():
    return {"pending": [{"id": k, **e} for k, e in SUGGESTIONS.items() if e["status"] == "pending"],
            "accepted": [{"id": k, **e} for k, e in SUGGESTIONS.items() if e["status"] == "accepted"]}

async def prospects(ws, frame):
    mode = os.environ.get("PROSPECTS", "on")
    if mode == "drop":
        return
    await asyncio.sleep(float(os.environ.get("PROSPECTS_SLOW", 0)))
    kind = frame["type"]
    if mode == "off":
        await ws.send(custom("refused", {"type": kind, "error": f"principal 'phone' may not send {kind!r}"}))
    elif kind == "prospects.news":
        await ws.send(custom("prospects.news", NEWS if mode == "old" else prospects_news(frame.get("range", "day"))))
    elif kind == "prospects.star" and mode == "old":
        await ws.send(custom("refused", {"type": kind, "error": f"principal 'phone' may not send {kind!r}"}))
    elif kind == "prospects.star":
        (STARS.add if frame["starred"] else STARS.discard)(frame["url"])
        await ws.send(custom("prospects.star", {"url": frame["url"], "starred": frame["starred"]}))
    elif kind == "prospects.answer" and frame.get("id") not in SUGGESTIONS:
        await ws.send(custom("prospects.read", {"error": "no such suggestion"}))
    else:
        if kind == "prospects.answer":
            if mode == "old" and not frame.get("status"):
                await ws.send(custom("prospects.read", {"error": "an answer is an event id and one of ('accepted', 'refused', 'pending')"}))
                return
            event = SUGGESTIONS[frame["id"]]
            event["status"] = frame.get("status") or event["status"]
            if "feedback" in frame and mode != "old":
                event["feedback"] = frame["feedback"]
        await ws.send(custom("prospects.read", prospects_read()))

def ev(type_, **kw):
    global seq
    seq += 1
    return json.dumps({"type": type_, "threadId": T, "timestamp": time.time(), "seq": seq, **kw})

def custom(name, value):
    return ev("CUSTOM", name=name, value=value)

TALKS = {"current": "t-now", "talks": [
    {"id": "t-now", "title": "Plan the week", "updated": "", "count": 2},
    {"id": "t-old", "title": "Old talk about trains", "updated": "2026-11-01T10:00:00", "count": 6}]}

JARVIS = float(os.environ.get("JARVIS", 0))
J = {"steps": 0, "running": False, "stopped": False, "started": False}
JID = "j-room"
JSTEPS = 6

def jmessages():
    done = not J["running"]
    tools = [{"id": f"jc{i}", "name": "web_search", "args": '{"query": "lunch places near the office"}',
              "result": "3 results" if done or i < J["steps"] else None, "at": 0} for i in range(max(1, (J["steps"] + 1) // 2))] if J["steps"] else []
    reply = {"id": "j2", "role": "assistant", "content": "" if J["running"] else ("Stopped." if J["stopped"] else "Two places are open."), "tools": tools}
    return [{"id": "j1", "role": "user", "content": "@jarvis where can we have lunch?"}, *([reply] if tools or not J["running"] else [])]

def listing():
    rows = list(TALKS["talks"])
    if JARVIS:
        rows.insert(0, {"id": JID, "title": "Lunch with the team", "updated": "2026-12-14T12:00:00", "count": 1 if J["running"] else 2,
                        **({"answering": True, "steps": J["steps"]} if J["running"] else {}), "source": {"kind": "jarvis"}})
    return {**TALKS, "talks": rows}

async def broadcast(frame):
    for other in list(SOCKETS - STALLED):
        try:
            await other.send(frame)
        except ConnectionClosed:
            pass

async def jarvis_turn():
    J["running"] = True
    await broadcast(custom("talk.list", listing()))
    for i in range(1, JSTEPS + 1):
        await asyncio.sleep(JARVIS)
        if not J["running"]:
            return
        J["steps"] = i
        await broadcast(custom("talk.list", listing()))
    J["running"] = False
    await broadcast(custom("talk.list", listing()))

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
    if JARVIS and not J["started"]:
        J["started"] = True
        asyncio.ensure_future(jarvis_turn())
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
        elif str(frame.get("type")).startswith("prospects."):
            asyncio.ensure_future(prospects(ws, frame))
        elif frame.get("type") == "talk.list":
            await ws.send(custom("talk.list", listing()))
        elif frame.get("type") == "chat.stop" and frame.get("talk") == JID:
            J["running"], J["stopped"] = False, True
            await broadcast(custom("talk.list", listing()))
        elif frame.get("type") == "talk.open":
            # surface's switch_talk: during an answer the talk comes back to read, not live.
            opened = {"id": frame["id"], "messages": [
                {"id": "o1", "role": "user", "content": "When does the train leave?"},
                {"id": "o2", "role": "assistant", "content": "At 9:12 from platform 4."}]}
            if frame["id"] == JID:
                opened = {"id": JID, "messages": jmessages()}
            if TURN or J["running"]:
                await ws.send(custom("talk.list", {**listing(), "view": opened}))
                # What surface sends a client that fell 256 frames behind, or one that reconnects.
                await asyncio.sleep(0.3)
                await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
            else:
                TALKS["current"] = frame["id"]
                LIVE[:] = opened["messages"]
                await ws.send(ev("MESSAGES_SNAPSHOT", messages=LIVE))
                await ws.send(custom("talk.list", listing()))
        elif frame.get("type") == "talk.delete":
            if frame.get("id") == TALKS["current"]:
                await ws.send(custom("talk.list", {"error": "the talk on screen cannot be deleted; open another one first"}))
            else:
                TALKS["talks"] = [t for t in TALKS["talks"] if t["id"] != frame.get("id")]
                await ws.send(custom("talk.list", listing()))
        elif frame.get("type") == "chat":
            TURN.append(asyncio.ensure_future(reply(ws, frame)))
        elif frame.get("type") == "chat.regenerate":
            # surface's on_chat_regenerate: back to before the last question, then ask again.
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
        # To every open socket, as surface broadcasts: a socket cut mid-answer does not stop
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
