package com.openjarvis.staff

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ApprovalCardTest {
  // The frame the Talk page's card sends (talk.ts `approvalFrame`, asserted in talk.test.ts).
  private val pageFrame = """{"type":"approval","id":"a1b2c3","decision":"approve"}"""

  private fun fields(json: String): Map<String, Any?> = JSONObject(json).let { o -> o.keys().asSequence().associateWith { o.opt(it) } }

  @Test fun buttonsSendThePagesFrame() {
    assertEquals(fields(pageFrame), fields(ApprovalCard.frame("a1b2c3", "approve")))
    assertEquals(fields(pageFrame.replace("approve", "deny")), fields(ApprovalCard.frame("a1b2c3", "deny")))
    assertFalse(JSONObject(ApprovalCard.frame("a1b2c3", "approve")).has("always"))
  }

  // A sink-policy ask as the approval gate queues it: the arguments are the call's Python repr.
  @Test fun sinkPolicyAskSaysWhatWhoAndWhy() {
    val row = JSONObject().put("payload", JSONObject()
      .put("tool", "web_search")
      .put("arguments", "{'query': 'flights to Lisbon in March', 'max_results': 5}")
      .put("taint", "chat, pii")
      .put("agent", "jarvis"))
    val card = ApprovalCard.of(row)
    assertEquals("Approve web_search?", card.title)
    assertEquals("web_search · jarvis", card.summary)
    assertEquals(listOf(
      "Asked by jarvis",
      "Asked because the turn read your chat and it carries personal details",
    ), card.lines.take(2))
    assertTrue(card.lines.contains("query: flights to Lisbon in March"))
    assertTrue(card.lines.contains("max results: 5"))
  }

  @Test fun codeAskShowsTheTaskAndTheFolder() {
    val row = JSONObject().put("payload", JSONObject()
      .put("tool", "code")
      .put("arguments", "{'levels': ['Find why the build fails'], 'cwd': '/work/repo'}"))
    val lines = ApprovalCard.of(row).lines
    assertTrue(lines.any { it.startsWith("levels: ") && it.contains("Find why the build fails") })
    assertTrue(lines.contains("cwd: /work/repo"))
  }

  @Test fun longOrUnparsedArgumentsStillShowCut() {
    val long = "x".repeat(1000)
    val lines = ApprovalCard.of(JSONObject().put("tool", "shell_exec").put("arguments", "rm $long")).lines
    assertEquals(1, lines.size)
    assertTrue(lines[0].endsWith("…") && lines[0].length < 450)
  }

  @Test fun aRowWithNothingFallsBackToItsDescription() {
    val card = ApprovalCard.of(JSONObject().put("description", "Install a package"))
    assertEquals("Approve an action?", card.title)
    assertEquals(listOf("Install a package"), card.lines)
  }
}
