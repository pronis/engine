package com.openjarvis.staff

import android.Manifest
import android.annotation.SuppressLint
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.voice.VoiceInteractionSession
import android.util.Log
import android.view.View
import android.view.WindowManager
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewAssetLoader

// The assistant's window: a clear WebView over the app in front, holding a small page of its own
// (frontend/assist.html, built into the APK's assets). It is served from the app's own origin, so
// the door, the sign-in and the settings are the app's, and the door already answers that origin.
// The page does the talking; this class gives it the window, the microphone and the way out.
@RequiresApi(31) // the services are enabled from Android 12 (res/values-v31/assistant.xml)
class AssistSession(context: Context) : VoiceInteractionSession(context) {
  private val main = Handler(Looper.getMainLooper())
  private val keyguard = context.getSystemService(KeyguardManager::class.java)
  private val audio = context.getSystemService(AudioManager::class.java)
  private var root: FrameLayout? = null
  private var web: WebView? = null
  private var ready = false
  private var shown = false

  // Music and videos stop while the person talks and the answer is read, and go on after.
  private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
    .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
    .setOnAudioFocusChangeListener {}
    .build()

  // Android keeps the panel up when the screen goes off: it would go on reading, then listen, in a pocket.
  private val screen = object : BroadcastReceiver() {
    override fun onReceive(c: Context, intent: Intent) = if (intent.action == Intent.ACTION_SCREEN_OFF) hide() else tell(locked = false)
  }

  override fun onCreate() {
    super.onCreate()
    // Nothing of the screen is read: the panel answers what is said, not what is shown.
    setDisabledShowContext(SHOW_WITH_ASSIST or SHOW_WITH_SCREENSHOT)
    window.window?.addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED)
  }

  override fun onCreateContentView(): View {
    // One shade over the whole screen, bars included: their white signs stay readable over a white app.
    window.window?.isNavigationBarContrastEnforced = false
    val frame = FrameLayout(context)
    frame.setBackgroundColor(SHADE)
    // The window runs under the system bars and the keyboard; the page is kept above them.
    ViewCompat.setOnApplyWindowInsetsListener(frame) { view, insets ->
      val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
      view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
      WindowInsetsCompat.CONSUMED
    }
    root = frame
    build()
    return frame
  }

  @SuppressLint("SetJavaScriptEnabled")
  private fun build() {
    val page = WebView(context)
    page.setBackgroundColor(Color.TRANSPARENT)
    page.settings.javaScriptEnabled = true
    page.settings.domStorageEnabled = true
    page.settings.allowFileAccess = false
    page.settings.allowContentAccess = false
    // The answer is read out with no tap first.
    page.settings.mediaPlaybackRequiresUserGesture = false
    val assets = WebViewAssetLoader.Builder()
      .setDomain(HOST)
      .setHttpAllowed(true)
      .addPathHandler("/$FOLDER/") { path -> asset(path) }
      .build()
    page.webViewClient = object : WebViewClient() {
      override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
        assets.shouldInterceptRequest(request.url)

      // A link in an answer opens in its own app; this view never leaves its page.
      override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        if (request.hasGesture() && request.url.scheme in setOf("https", "http", "mailto", "tel")) {
          leave(Intent(Intent.ACTION_VIEW, request.url))
        }
        return true
      }

      // The system took the page's process back while it was hidden: the next long press gets a new one.
      override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
        root?.removeView(view)
        view.destroy()
        web = null
        ready = false
        if (shown) hide()
        return true
      }
    }
    page.webChromeClient = object : WebChromeClient() {
      override fun onPermissionRequest(request: PermissionRequest) {
        val mic = PermissionRequest.RESOURCE_AUDIO_CAPTURE
        if (request.origin.host == HOST && mic in request.resources && shown && hasMic()) request.grant(arrayOf(mic))
        else request.deny()
      }
    }
    page.addJavascriptInterface(Bridge(), "PronisAssist")
    page.loadUrl("http://$HOST/$FOLDER/assist.html")
    root?.addView(page, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
    web = page
  }

  private fun asset(path: String): WebResourceResponse? {
    val stream = try { context.assets.open("$FOLDER/$path") } catch (e: java.io.IOException) { return null }
    val mime = MIME[path.substringAfterLast('.')] ?: "application/octet-stream"
    return WebResourceResponse(mime, if (mime.startsWith("text/")) "utf-8" else null, 200, "OK", mapOf("Content-Security-Policy" to CSP, "Cache-Control" to "no-cache"), stream)
  }

  private fun hasMic() = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

  override fun onShow(args: Bundle?, showFlags: Int) {
    super.onShow(args, showFlags)
    shown = true
    KeepAliveService.panel = true
    if (web == null) build()
    web?.onResume()
    val changes = IntentFilter(Intent.ACTION_USER_PRESENT).apply { addAction(Intent.ACTION_SCREEN_OFF) }
    ContextCompat.registerReceiver(context, screen, changes, ContextCompat.RECEIVER_NOT_EXPORTED)
    if (args?.getBoolean(UNLOCKED) == true) tell(locked = false) else tell()
  }

  override fun onHide() {
    super.onHide()
    left()
  }

  private fun left() {
    if (!shown) return
    shown = false
    KeepAliveService.panel = false
    context.unregisterReceiver(screen)
    audio.abandonAudioFocusRequest(focus)
    // Not WebView.onPause: an answer still coming is finished and kept in the app's chats.
    call("hide()")
  }

  override fun onDestroy() {
    left() // another assistant was picked while this one was open: no onHide comes
    web?.destroy()
    web = null
    super.onDestroy()
  }

  // Said on every show, and again once the phone is unlocked: a locked phone neither listens nor shows a chat.
  // The word of the unlock itself counts: the keyguard still answers "locked" while that word arrives.
  private fun tell(locked: Boolean = keyguard.isKeyguardLocked) {
    if (!shown) return
    if (!locked) audio.requestAudioFocus(focus)
    call("show({ locked: $locked, mic: ${hasMic()} })")
  }

  private fun call(what: String) {
    if (ready) web?.evaluateJavascript("window.pronisAssist.$what", null)
  }

  private fun leave(intent: Intent) {
    try {
      context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (e: android.content.ActivityNotFoundException) {
      Log.w("AssistSession", "nothing opens ${intent.data?.scheme}")
      return
    }
    hide()
  }

  // Called by the page, on the WebView's own thread.
  inner class Bridge {
    /** The page has set `window.pronisAssist` and can be told it is on screen. */
    @JavascriptInterface
    fun ready() {
      main.post { ready = true; tell() }
    }

    @JavascriptInterface
    fun close() {
      main.post { hide() }
    }

    /** The app, on the talk or chat this panel was in. */
    @JavascriptInterface
    fun open(path: String) {
      main.post { leave(app().putExtra(MainActivity.OPEN, path)) }
    }

    /** The app, asking for the microphone: this window cannot ask. */
    @JavascriptInterface
    fun askMic() {
      main.post { leave(app().putExtra(MainActivity.ASK_MIC, true)) }
    }

    /** The lock screen's question, then this panel again. */
    @JavascriptInterface
    fun unlock() {
      main.post { leave(Intent(context, UnlockActivity::class.java)) }
    }

    /** A question went to the owner's own Pronis: its answer is told if the panel closes first. */
    @JavascriptInterface
    fun asked() {
      KeepAliveService.awaiting = true
    }
  }

  private fun app() = Intent(context, MainActivity::class.java)

  companion object {
    /** in the arguments of a show: the person just unlocked the phone for it (UnlockActivity) */
    const val UNLOCKED = "unlocked"
    private const val HOST = "tauri.localhost"
    private const val FOLDER = "assist"
    private const val SHADE = 0x59000000
    private val MIME = mapOf("html" to "text/html", "js" to "text/javascript", "mjs" to "text/javascript", "wasm" to "application/wasm", "css" to "text/css", "svg" to "image/svg+xml", "woff2" to "font/woff2", "png" to "image/png")
    // The app's own policy (tauri.conf.json); a debug build may reach a plain-http door, as its network config allows.
    private val CSP = "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; connect-src 'self' https: wss:" +
      (if (BuildConfig.DEBUG) " http: ws:" else "") + "; img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self'"
  }
}
