package com.openjarvis.staff

import android.annotation.SuppressLint
import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.os.Bundle
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import android.speech.RecognitionService
import android.speech.SpeechRecognizer

// The three services Android asks of an app before it can be chosen as the phone's assistant. The
// long press then opens AssistSession over whatever app is in front.
class AssistService : VoiceInteractionService() {
  override fun onReady() {
    super.onReady()
    running = this
  }

  override fun onShutdown() {
    running = null
    super.onShutdown()
  }

  companion object {
    /** Set while Pronis is the phone's assistant: only the service itself may open the panel. */
    @SuppressLint("StaticFieldLeak") // cleared in onShutdown
    var running: AssistService? = null
  }
}

// The lock screen's own question (PIN, pattern, face), asked from the panel: the panel covers that
// question and a session cannot ask it, so this clear activity does, and opens the panel again after.
class UnlockActivity : Activity() {
  private var asked = false

  // Not in onCreate: a question asked before this window stands over the lock screen is cancelled as it arrives there.
  override fun onWindowFocusChanged(hasFocus: Boolean) {
    super.onWindowFocusChanged(hasFocus)
    if (!hasFocus || asked) return
    asked = true
    getSystemService(KeyguardManager::class.java).requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
      override fun onDismissSucceeded() {
        AssistService.running?.showSession(Bundle().apply { putBoolean(AssistSession.UNLOCKED, true) }, 0)
        finish()
      }

      override fun onDismissCancelled() = finish()
      override fun onDismissError() = finish()
    })
  }
}

class AssistSessionService : VoiceInteractionSessionService() {
  override fun onNewSession(args: Bundle?): VoiceInteractionSession = AssistSession(this)
}

// Android asks an assistant for a recognizer even when it never uses one: the panel sends its
// recording to the person's own Pronis (assist/Assist.tsx). Nothing can bind this; if the system does, it refuses.
class AssistRecognitionService : RecognitionService() {
  override fun onStartListening(intent: Intent?, listener: Callback) {
    try {
      listener.error(SpeechRecognizer.ERROR_CLIENT)
    } catch (e: android.os.RemoteException) {
      // the caller went away
    }
  }

  override fun onStopListening(listener: Callback) {}
  override fun onCancel(listener: Callback) {}
}
