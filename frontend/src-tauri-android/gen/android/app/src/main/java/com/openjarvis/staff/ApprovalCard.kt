package com.openjarvis.staff

import org.json.JSONException
import org.json.JSONObject

// What an approval notification says, and the frame its buttons send. Kept apart from the service
// so a JVM test reads it (ApprovalCardTest): the frame must stay the Talk page's own (talk.ts
// `approvalFrame`), a one-off decision with no `always` (D.128), so a notification grants nothing
// the page could not.
object ApprovalCard {
  class Text(val title: String, val summary: String, val lines: List<String>)

  private const val VALUE_MAX = 400

  // Why the engine asks, from the taint labels the approval gate puts on a sink-policy ask.
  private val REASONS = mapOf(
    "chat" to "the turn read your chat",
    "pii" to "it carries personal details",
    "secret" to "it carries a secret",
    "user_private" to "the turn read a private note",
    "external" to "the turn read outside content (a web page, a mail)",
  )

  fun frame(id: String, decision: String): String =
    JSONObject().put("type", "approval").put("id", id).put("decision", decision).toString()

  /** The card as the notification shows it: the tool, who asks, why, then the call in full. */
  fun of(row: JSONObject): Text {
    val payload = row.optJSONObject("payload")
    val tool = str(payload, "tool") ?: str(row, "tool") ?: str(payload, "action") ?: str(row, "action")
      ?: str(row, "capability") ?: str(row, "summary") ?: "an action"
    val who = str(payload, "agent") ?: str(row, "agent_name") ?: str(row, "agent") ?: str(row, "agent_id")
    val lines = mutableListOf<String>()
    if (who != null) lines.add("Asked by $who")
    val taint = str(payload, "taint")
    if (taint != null) {
      val why = taint.split(",").map { it.trim() }.filter { it.isNotEmpty() }.map { REASONS[it] ?: it }
      lines.add("Asked because ${why.joinToString(" and ")}")
    }
    lines.addAll(call(payload?.opt("arguments") ?: row.opt("arguments") ?: row.opt("detail")))
    if (lines.isEmpty()) str(row, "description")?.let { lines.add(cut(it)) }
    return Text("Approve $tool?", if (who != null) "$tool · $who" else tool, lines)
  }

  // The arguments one per line: a query, a task, a folder. The engine sends them as a JSON object,
  // or as its text.
  private fun call(raw: Any?): List<String> {
    if (raw == null || raw == JSONObject.NULL) return emptyList()
    val args = raw as? JSONObject ?: try {
      JSONObject(raw.toString())
    } catch (e: JSONException) {
      return listOf(cut(raw.toString())).filter { it.isNotEmpty() }
    }
    return args.keys().asSequence().mapNotNull { key ->
      val value = args.opt(key)
      if (value == null || value == JSONObject.NULL || value.toString().isEmpty()) null
      else "${key.replace('_', ' ')}: ${cut(value.toString())}"
    }.toList()
  }

  private fun cut(s: String) = if (s.length > VALUE_MAX) s.take(VALUE_MAX) + "…" else s

  private fun str(o: JSONObject?, key: String): String? =
    o?.opt(key)?.takeIf { it != JSONObject.NULL }?.toString()?.takeIf { it.isNotEmpty() }
}
