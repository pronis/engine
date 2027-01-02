package com.openjarvis.staff

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.BitmapFactory
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONException
import org.json.JSONObject

// The owner app's own link to the Talk thread while it is in the background. Chromium freezes a
// hidden page's timers after about 5 minutes even under a foreground service (2026-11-14, hs36),
// so the page cannot be the one listening: this service holds a second WebSocket to the door,
// reads only the approvals and the Claude Code questions from it, and posts "Approval waiting" once per id and "Question waiting" once per open question (a label, never its text); it also tells the
// answer to a question asked in the app (KeepAlive.asked) once it ends. The page keeps everything
// else. Started by the page with its socket address (HaiKeepAlive.start, owner build
// only). Android requires the ongoing notification; its channel is the quietest there is.
class KeepAliveService : Service() {
  private val main = Handler(Looper.getMainLooper())
  // The ping finds a link that died without a close (the laptop slept); uvicorn answers it.
  private val client = OkHttpClient.Builder().pingInterval(30, TimeUnit.SECONDS).build()
  private var url: String? = null
  private var socket: WebSocket? = null
  private var retryMs = RETRY_MIN_MS
  private val connect = Runnable { open() }
  // Approval ids pending now, and every id already told about: one notification per id.
  private val pending = mutableSetOf<String>()
  private val told = mutableSetOf<String>()
  // Claude Code questions open now (id -> label); one notification each, until it closes.
  private val questions = mutableMapOf<String, String>()
  // The row each told card was drawn from, to redraw it with a note when a button is pressed.
  private val cards = mutableMapOf<String, JSONObject>()
  // The answer to the asked question is being written; its talk's name, from the talk list.
  private var turn = false
  private var current: String? = null
  private val titles = mutableMapOf<String, String>()
  private var naming = false
  private val announce = Runnable { answered() }

  override fun onBind(intent: Intent?): IBinder? = null

  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    val manager = getSystemService(NotificationManager::class.java)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
      manager.createNotificationChannel(
        NotificationChannel(CHANNEL, "Connection to ${getString(R.string.app_name)}", NotificationManager.IMPORTANCE_MIN).apply {
          description = "Keeps the app connected so approvals reach you while it is in the background."
          setShowBadge(false)
        })
      manager.createNotificationChannel(
        NotificationChannel(APPROVALS, "Approvals", NotificationManager.IMPORTANCE_HIGH).apply {
          description = "An agent waits for your answer."
        })
      manager.createNotificationChannel(
        NotificationChannel(ANSWERS, "Answers", NotificationManager.IMPORTANCE_DEFAULT).apply {
          description = "An answer to what you asked in Talk arrived while the app was in the background."
        })
    }
    val notification: Notification = notice(CHANNEL)
      .setContentTitle("${getString(R.string.app_name)} connected")
      .setContentText("Approvals reach you while the app is in the background.")
      .setContentIntent(openApp())
      .setOngoing(true)
      .setPriority(NotificationCompat.PRIORITY_MIN)
      .setCategory(NotificationCompat.CATEGORY_SERVICE)
      .build()
    try {
      ServiceCompat.startForeground(this, ID, notification,
        if (Build.VERSION.SDK_INT >= 34) ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING else 0)
    } catch (e: RuntimeException) {
      // Android 12+ may refuse a restart from the background; the page starts it again when opened.
      if (intent?.action == ACTION_STOP) clearCards(this)
      stopSelf(startId)
      return START_NOT_STICKY
    }
    // A restart after the system killed the process carries no intent: the last address is kept.
    val saved = getSharedPreferences(PREFS, MODE_PRIVATE)
    val next = intent?.getStringExtra(EXTRA_URL)?.also { saved.edit().putString(EXTRA_URL, it).apply() }
      ?: saved.getString(EXTRA_URL, null)
    // Stopped by the page, or started with no address to listen on (a card pressed after the stop):
    // startForeground has been called, as Android requires, so it can end now. Not sticky.
    if (intent?.action == ACTION_STOP || next == null) {
      // A start queued before the stop has just saved its address again.
      if (intent?.action == ACTION_STOP) saved.edit().remove(EXTRA_URL).apply()
      clearCards(this)
      // A start delivered after this one keeps the process: it must reconnect and post its cards afresh.
      main.removeCallbacksAndMessages(null)
      socket?.close(1000, null)
      socket = null
      url = null
      pending.clear()
      told.clear()
      cards.clear()
      questions.clear()
      naming = false
      turn = false
      ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
      // With its id: a start queued after this stop still runs and reaches startForeground.
      stopSelf(startId)
      return START_NOT_STICKY
    }
    if (intent?.action == ACTION_ANSWER) {
      answer(intent.getStringExtra(EXTRA_ID).orEmpty(), intent.getStringExtra(EXTRA_DECISION).orEmpty())
    }
    if (next != url) {
      url = next
      socket?.close(1000, null)
      socket = null
      retryMs = RETRY_MIN_MS
      open()
    } else if (socket == null) {
      // The page asked again: after the door refused this phone, or mid-backoff.
      main.removeCallbacks(connect)
      open()
    }
    // Sticky: killed in the background (2026-12-20, nothing listened for 20 hours), the system
    // restarts it with the saved address, so approvals reach the phone without opening the app.
    return START_STICKY
  }

  override fun onDestroy() {
    main.removeCallbacksAndMessages(null)
    socket?.close(1000, null)
    socket = null
    super.onDestroy()
  }

  private fun open() {
    val target = url ?: return
    val request = try { Request.Builder().url(target).build() } catch (e: IllegalArgumentException) { return }
    socket = client.newWebSocket(request, Listener())
  }

  private fun retry() {
    main.removeCallbacks(connect)
    main.postDelayed(connect, retryMs)
    retryMs = minOf(retryMs * 2, RETRY_MAX_MS)
  }

  // OkHttp calls back on its own threads; all state lives on the main thread.
  private inner class Listener : WebSocketListener() {
    override fun onOpen(webSocket: WebSocket, response: Response) {
      main.post { if (socket === webSocket) retryMs = RETRY_MIN_MS }
    }

    override fun onMessage(webSocket: WebSocket, text: String) {
      main.post { if (socket === webSocket) read(text) }
    }

    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
      webSocket.close(1000, null)
      main.post {
        if (socket !== webSocket) return@post
        socket = null
        // 1008: the door refused this phone; retrying changes nothing until the page asks again.
        if (code != 1008) retry()
      }
    }

    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
      main.post {
        if (socket !== webSocket) return@post
        socket = null
        retry()
      }
    }
  }

  // The approvals and the turn in one frame, read as src/lib/talk.ts `reduce` reads them.
  private fun read(text: String) {
    val ev = try { JSONObject(text) } catch (e: JSONException) { return }
    when (ev.optString("type")) {
      "STATE_DELTA" -> {
        val ops = ev.optJSONArray("delta")
        for (i in 0 until (ops?.length() ?: 0)) {
          val op = ops!!.optJSONObject(i)
          if (op != null && str(op, "path") == "/chat_turn") replying(op.optBoolean("value"))
        }
      }
      "STATE_SNAPSHOT" -> {
        replying(ev.optJSONObject("snapshot")?.optBoolean("chat_turn") ?: false)
        val activity = ev.optJSONObject("snapshot")?.optJSONObject("activity")
        val now = mutableMapOf<String, JSONObject>()
        activity?.keys()?.forEach { key ->
          val row = activity.optJSONObject(key)
          if (row != null && str(row, "activityType") == "approval" && str(row, "status") == "pending") now[bare(key)] = row
        }
        // The sets die with the process, so a card still on screen is read from the system too.
        for (id in (pending + shown(APPROVAL_ID)) - now.keys) resolved(id)
        for ((id, row) in now) waiting(id, row)
      }
      "ACTIVITY_SNAPSHOT" -> if (str(ev, "activityType") == "approval") {
        val content = ev.optJSONObject("content")
        val id = bare(str(ev, "messageId"))
        if (content != null && str(content, "status") == "pending") waiting(id, content) else resolved(id)
      }
      "ACTIVITY_DELTA" -> if (str(ev, "activityType") == "approval") {
        val patch = ev.optJSONArray("patch")
        var status: String? = null
        for (i in 0 until (patch?.length() ?: 0)) {
          val op = patch!!.optJSONObject(i)
          if (op != null && str(op, "path") == "/status") status = str(op, "value")
        }
        val id = bare(str(ev, "messageId"))
        if (status == "pending") waiting(id, null) else if (status != null) resolved(id)
      }
      "CUSTOM" -> {
        val value = ev.optJSONObject("value") ?: JSONObject()
        val id = bare(str(value, "approval_id") ?: str(value, "id") ?: str(value, "action_id"))
        when (str(ev, "name")) {
          "approval.requested" -> waiting(id, value)
          "approval.resolved" -> resolved(id)
          "approval.failed" -> failed(id, str(value, "reason"))
          "talk.list" -> listed(value)
          "question.open" -> str(value, "id")?.let { asked(it, str(value, "label"), again = true) }
          "question.closed" -> str(value, "id")?.let { answeredQuestion(it) }
          "question.snapshot" -> {
            val now = mutableMapOf<String, String?>()
            val list = value.optJSONArray("questions")
            for (i in 0 until (list?.length() ?: 0)) {
              val q = list!!.optJSONObject(i) ?: continue
              str(q, "id")?.let { now[it] = str(q, "label") }
            }
            // Authoritative, as the approvals' snapshot: one answered while the phone slept is gone.
            // The map dies with the process, so what is still showing is read from the system.
            for (id in shown(QUESTION_ID) - now.keys) answeredQuestion(id)
            for (id in questions.keys - now.keys) answeredQuestion(id)
            for ((id, label) in now) asked(id, label, again = false)
          }
        }
      }
    }
  }

  // A turn that starts after the app asked is the answer; its end (live, or read from the snapshot
  // after a reconnect) is told once. A turn the cockpit started is never told.
  private fun replying(on: Boolean) {
    if (on) {
      if (awaiting) turn = true
      return
    }
    if (!turn) return
    turn = false
    awaiting = false
    if (inFront || panel) return
    // A new talk is named after its first answer: ask for the list, and tell without a name if
    // it does not come.
    naming = socket?.send("{\"type\":\"talk.list\"}") == true
    if (naming) main.postDelayed(announce, NAME_WAIT_MS) else answered()
  }

  private fun listed(value: JSONObject) {
    current = str(value, "current") ?: current
    val talks = value.optJSONArray("talks")
    for (i in 0 until (talks?.length() ?: 0)) {
      val talk = talks!!.optJSONObject(i) ?: continue
      val id = str(talk, "id") ?: continue
      titles[id] = str(talk, "title") ?: continue
    }
    if (naming) {
      main.removeCallbacks(announce)
      answered()
    }
  }

  // The talk's name only, never the answer: the lock screen shows it.
  private fun answered() {
    naming = false
    if (inFront || panel) return
    val notification = notice(ANSWERS)
      .setContentTitle("Answer ready")
      .setContentText(current?.let { titles[it] } ?: "Talk")
      .setContentIntent(openTalk())
      .setAutoCancel(true)
      .setCategory(NotificationCompat.CATEGORY_MESSAGE)
      .build()
    try {
      NotificationManagerCompat.from(this).notify(ANSWER_ID, notification)
    } catch (e: SecurityException) {
      // notifications not allowed; the answer is in Talk
    }
  }

  private fun waiting(id: String, row: JSONObject?) {
    if (id.isEmpty()) return
    pending.add(id)
    if (!told.add(id)) return
    // Still on screen from before a restart: keep its row for a redraw, never ring it again.
    if (id in shown(APPROVAL_ID)) row?.let { cards[id] = it } else tell(id, row ?: JSONObject())
  }

  private fun resolved(id: String) {
    pending.remove(id)
    cards.remove(id)
    // Answered elsewhere (the cockpit, the open app): the notification has nothing left to ask.
    NotificationManagerCompat.from(this).cancel(id, APPROVAL_ID)
  }

  // A question waits in a cockpit terminal. The label is all the phone ever gets (the lock screen
  // shows it), so there is nothing to answer here: a tap opens the app, the answer is typed at the
  // desk. Told even with the app in front, which shows no card for it.
  // A live open (again) rings even for an id already showing: the same session asks anew, and one
  // notification per id is replaced. A snapshot never re-rings what is already on screen.
  private fun asked(id: String, label: String?, again: Boolean) {
    questions[id] = label ?: ""
    if (!again && id in shown(QUESTION_ID)) return
    val notification = notice(APPROVALS)
      .setContentTitle("Question waiting")
      .setContentText(label ?: "Claude Code asks you a question")
      .setContentIntent(openApp())
      .setPriority(NotificationCompat.PRIORITY_HIGH)
      .setCategory(NotificationCompat.CATEGORY_MESSAGE)
      .setGroup("question-$id")
      .build()
    try {
      NotificationManagerCompat.from(this).notify(id, QUESTION_ID, notification)
    } catch (e: SecurityException) {
      // notifications not allowed; the question waits in the terminal
    }
  }

  // Every notification starts here: the status bar shows only the white-on-transparent glyph
  // (res/drawable/ic_stat_pronis.xml), never the launcher icon, which Android draws as a blob;
  // the full-colour face (res/drawable-nodpi/ic_face_large.png) is the picture beside the text.
  private fun notice(channel: String) = NotificationCompat.Builder(this, channel)
    .setSmallIcon(R.drawable.ic_stat_pronis)
    .setLargeIcon(BitmapFactory.decodeResource(resources, R.drawable.ic_face_large))
    .setColor(ContextCompat.getColor(this, R.color.pronis_accent))

  private fun shown(kind: Int): Set<String> =
    try {
      getSystemService(NotificationManager::class.java).activeNotifications
        .filter { it.id == kind }.mapNotNull { it.tag }.toSet()
    } catch (e: RuntimeException) {
      emptySet() // some systems refuse the listing; never crash the listener over it
    }

  // Answered anywhere: its notification has nothing left to ask, and the same session may ask again.
  private fun answeredQuestion(id: String) {
    questions.remove(id)
    NotificationManagerCompat.from(this).cancel(id, QUESTION_ID)
  }

  // The card in full, expanded, with Approve and Deny. Locked, the phone shows only that an approval
  // waits: the content and the buttons come after unlocking, and Approve asks for the unlock again.
  private fun tell(id: String, row: JSONObject) {
    // The open app shows the card itself. The assistant panel may close with it unanswered, so it is told beside that.
    if (inFront) return
    cards[id] = row
    post(id, card(row, id, null))
  }

  private fun card(row: JSONObject, id: String, note: String?): NotificationCompat.Builder {
    val text = ApprovalCard.of(row)
    val body = (listOfNotNull(note) + text.lines).joinToString("\n")
    val hidden = notice(APPROVALS)
      .setContentTitle("${getString(R.string.app_name)} needs your approval")
      .build()
    return notice(APPROVALS)
      .setContentTitle(text.title)
      .setContentText(note ?: text.summary)
      .setStyle(NotificationCompat.BigTextStyle().bigText(body))
      .setContentIntent(openApp())
      .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
      .setPublicVersion(hidden)
      .setPriority(NotificationCompat.PRIORITY_HIGH)
      .setCategory(NotificationCompat.CATEGORY_MESSAGE)
      // A group of its own: Android bundles an app's ungrouped notifications once there are four
      // (connected, an answer, two cards) and a bundled card shows no Approve or Deny.
      .setGroup("approval-$id")
      .addAction(NotificationCompat.Action.Builder(0, "Approve", decide(id, "approve"))
        .setAuthenticationRequired(true).build())
      .addAction(NotificationCompat.Action.Builder(0, "Deny", decide(id, "deny")).build())
  }

  private fun post(id: String, builder: NotificationCompat.Builder) {
    try {
      NotificationManagerCompat.from(this).notify(id, APPROVAL_ID, builder.build())
    } catch (e: SecurityException) {
      // notifications not allowed; the card still waits in the app
    }
  }

  private fun decide(id: String, decision: String): PendingIntent {
    val intent = Intent(this, KeepAliveService::class.java).setAction(ACTION_ANSWER)
      .putExtra(EXTRA_ID, id).putExtra(EXTRA_DECISION, decision)
    val code = "$id/$decision".hashCode()
    val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
    return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) PendingIntent.getForegroundService(this, code, intent, flags)
    else PendingIntent.getService(this, code, intent, flags)
  }

  // A button pressed: the same one-off frame the page's card sends. The notification stays until
  // surface says the card is resolved (resolved() cancels it), so a frame that got lost is seen.
  private fun answer(id: String, decision: String) {
    if (id.isEmpty() || (decision != "approve" && decision != "deny")) return
    val row = cards[id] ?: JSONObject()
    val sent = socket?.send(ApprovalCard.frame(id, decision)) == true
    val note = if (!sent) "Not sent: no connection to the door. Open the app to answer."
      else if (decision == "approve") "Approving…" else "Denying…"
    post(id, card(row, id, note).setOnlyAlertOnce(true).setSilent(true))
  }

  private fun failed(id: String, reason: String?) {
    val row = cards[id] ?: return
    post(id, card(row, id, "Not answered: ${reason ?: "the engine did not take it"}").setSilent(true))
  }

  private fun openApp(): PendingIntent = PendingIntent.getActivity(
    this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
    PendingIntent.FLAG_IMMUTABLE)

  private fun openTalk(): PendingIntent = PendingIntent.getActivity(
    this, 1, Intent(this, MainActivity::class.java).putExtra(MainActivity.OPEN, "/talk")
      .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

  companion object {
    private const val CHANNEL = "hai-connected"
    private const val APPROVALS = "hai-approvals"
    private const val ANSWERS = "hai-answers"
    private const val ID = 4207
    private const val APPROVAL_ID = 4208
    private const val ANSWER_ID = 4209
    private const val QUESTION_ID = 4210
    private const val ACTION_ANSWER = "com.openjarvis.staff.ANSWER"
    private const val ACTION_STOP = "com.openjarvis.staff.STOP"
    private const val EXTRA_ID = "id"
    private const val EXTRA_DECISION = "decision"
    private const val NAME_WAIT_MS = 3_000L
    private const val EXTRA_URL = "url"
    private const val PREFS = "keep_alive"
    private const val RETRY_MIN_MS = 1_000L
    private const val RETRY_MAX_MS = 60_000L

    // Set by MainActivity's onStart/onStop. Not ProcessLifecycleOwner: it reports the stop 700 ms
    // late, and an approval in that window was counted as seen in front and never told.
    @Volatile var inFront = false

    // The assistant panel is open (AssistSession): it shows its own answers.
    @Volatile var panel = false

    // Set by the page when it sends a question (KeepAlive.asked): only that turn's end is told.
    @Volatile var awaiting = false

    private fun bare(id: String?) = (id ?: "").removePrefix("approval-")

    // A field as JS truthiness reads it: absent, null and "" are all missing.
    private fun str(o: JSONObject?, key: String): String? =
      o?.opt(key)?.takeIf { it != JSONObject.NULL }?.toString()?.takeIf { it.isNotEmpty() }

    fun start(context: Context, url: String) {
      val intent = Intent(context, KeepAliveService::class.java).putExtra(EXTRA_URL, url)
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(intent)
      else context.startService(intent)
    }

    // Sticky would restart the service with the saved address: clear it before stopping. The stop is
    // an intent, not stopService: a start the page sent a moment ago must reach startForeground
    // first, or Android kills the app for a startForegroundService that never did. The service
    // also clears its approval and question notifications, whose buttons would restart it.
    fun stop(context: Context) {
      context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(EXTRA_URL).apply()
      awaiting = false
      val intent = Intent(context, KeepAliveService::class.java).setAction(ACTION_STOP)
      try {
        context.startService(intent)
      } catch (e: IllegalStateException) {
        // The app is not in front, so the system refuses a start; nothing then waits on startForeground.
        context.stopService(Intent(context, KeepAliveService::class.java))
        clearCards(context)
      }
    }

    // Only the approval and question cards, whose buttons would restart the service; "Answer ready" stays.
    private fun clearCards(context: Context) {
      val manager = NotificationManagerCompat.from(context)
      try {
        context.getSystemService(NotificationManager::class.java).activeNotifications
          .filter { it.id == APPROVAL_ID || it.id == QUESTION_ID }
          .forEach { manager.cancel(it.tag, it.id) }
      } catch (e: RuntimeException) {
        // Some systems refuse the listing; a stop is best effort and never takes the app down.
      }
    }
  }
}
