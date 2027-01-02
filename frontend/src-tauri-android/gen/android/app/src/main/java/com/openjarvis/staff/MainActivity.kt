package com.openjarvis.staff

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.ContentValues
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.provider.Settings
import android.service.voice.VoiceInteractionService
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.WebView
import org.json.JSONObject
import androidx.activity.enableEdgeToEdge
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

class MainActivity : TauriActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    enableEdgeToEdge()
    super.onCreate(savedInstanceState)
    // The WebView reports no safe-area insets, so the activity pads its own content below the status bar,
    // above the gesture bar and above the keyboard instead of letting the page draw under them.
    val content = findViewById<android.view.View>(android.R.id.content)
    ViewCompat.setOnApplyWindowInsetsListener(content) { view, insets ->
      val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
      view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
      WindowInsetsCompat.CONSUMED
    }
  }

  private var web: WebView? = null

  override fun onWebViewCreate(webView: WebView) {
    web = webView
    webView.addJavascriptInterface(Update(), "HaiUpdate")
    UpdateInstaller.listener = { state -> tellPage(state) }
    webView.addJavascriptInterface(Gallery(), "HaiGallery")
    webView.addJavascriptInterface(Files(), "HaiFiles")
    webView.addJavascriptInterface(KeepAlive(), "HaiKeepAlive")
    webView.addJavascriptInterface(Assistant(), "HaiAssistant")
  }

  override fun onPostCreate(savedInstanceState: Bundle?) {
    super.onPostCreate(savedInstanceState)
    if (savedInstanceState == null && intent.getBooleanExtra(ASK_MIC, false)) askMic()
  }

  // A notification's tap, or the assistant panel's "Open in Pronis", on a running app: the page
  // moves to what it names (App.tsx). A cold start needs nothing: the owner build opens on Talk,
  // and the panel's chat is the saved store's active one.
  override fun onNewIntent(intent: Intent) {
    super.onNewIntent(intent)
    if (intent.getBooleanExtra(ASK_MIC, false)) askMic()
    val open = intent.getStringExtra(OPEN) ?: return
    // This activity is exported: another app's extra reaches the page only in one of these two shapes.
    if (open == "/talk" || CHAT.matches(open)) {
      web?.evaluateJavascript("window.dispatchEvent(new CustomEvent('pronis-open', { detail: '$open' }))", null)
    }
  }

  // The assistant panel has no activity to ask from (AssistSession.kt), so it asks here. After
  // two refusals Android shows no question: the app's own settings page is then the only way.
  private fun askMic() {
    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) return
    requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), MIC_REQUEST)
  }

  override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
    super.onRequestPermissionsResult(requestCode, permissions, grantResults)
    if (requestCode != MIC_REQUEST || grantResults.isEmpty()) return
    if (grantResults[0] != PackageManager.PERMISSION_GRANTED && !shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) {
      startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
    }
  }

  // Settings' "Phone assistant" rows (src/lib/assistant.ts).
  inner class Assistant {
    /** "unsupported" (before Android 12), "on" when this app is the phone's assistant, else "off". */
    @JavascriptInterface
    fun status(): String = when {
      !resources.getBoolean(R.bool.assistant_supported) -> "unsupported"
      VoiceInteractionService.isActiveService(this@MainActivity, ComponentName(this@MainActivity, AssistService::class.java)) -> "on"
      else -> "off"
    }

    @JavascriptInterface
    fun mic(): Boolean = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    @JavascriptInterface
    fun askMic() = runOnUiThread { this@MainActivity.askMic() }

    /** Android has no question an app could ask for this role: the person picks it on this page. */
    @JavascriptInterface
    fun choose() = runOnUiThread {
      try {
        startActivity(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))
      } catch (e: ActivityNotFoundException) {
        startActivity(Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS))
      }
    }
  }

  override fun onStart() {
    super.onStart()
    KeepAliveService.inFront = true
  }

  override fun onStop() {
    KeepAliveService.inFront = false
    super.onStop()
  }

  // The owner build hands its Talk socket address to the background listener (src/lib/talkLive.ts).
  // The service outlives this activity: it holds its own socket, not the page's.
  inner class KeepAlive {
    @JavascriptInterface
    fun start(url: String) {
      runOnUiThread {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
          requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0)
        }
        try {
          KeepAliveService.start(this@MainActivity, url)
        } catch (e: IllegalStateException) {
          // Android refuses a foreground service started from the background; the page asks again on its next start.
        }
      }
    }

    // The door no longer says this is the owner's app: the service ends and forgets its address.
    @JavascriptInterface
    fun stop() {
      runOnUiThread { KeepAliveService.stop(this@MainActivity) }
    }

    // The page sent a question: the service tells its answer if it ends while the app is away.
    @JavascriptInterface
    fun asked() {
      KeepAliveService.awaiting = true
    }
  }

  // How an update goes, as a `pronis-update` event the page listens for (src/lib/androidUpdate.ts).
  private fun tellPage(state: JSONObject) {
    runOnUiThread { web?.evaluateJavascript("window.dispatchEvent(new CustomEvent('pronis-update', { detail: $state }))", null) }
  }

  // One tap downloads, checks and installs the door's newer APK (UpdateInstaller.kt).
  inner class Update {
    @JavascriptInterface
    fun install(url: String, sha256: String, size: Double) {
      runOnUiThread { UpdateInstaller(this@MainActivity) { tellPage(it) }.install(url, sha256, size.toLong()) }
    }

    // Called on the WebView's bridge thread, never the main one, so the blocking read is allowed.
    @JavascriptInterface
    fun manifest(): String = UpdateInstaller.manifest()
  }

  // The page saves a picture or a video into the phone's gallery (Pictures or Movies/<app name>); a WebView ignores <a download>.
  inner class Gallery {
    @JavascriptInterface
    fun save(dataUrl: String, name: String): Boolean {
      // shortcut: Android 9 and older would need the storage permission, so they get no gallery save.
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return false
      val match = Regex("^data:(image/png|image/jpeg|video/mp4);base64,(.+)$").find(dataUrl) ?: return false
      val bytes = try { Base64.decode(match.groupValues[2], Base64.DEFAULT) } catch (e: IllegalArgumentException) { return false }
      if (bytes.size > MAX_BYTES) return false
      val mime = match.groupValues[1]
      val video = mime.startsWith("video/")
      val folder = if (video) "Movies" else "Pictures"
      val media = if (video) MediaStore.Video.Media.EXTERNAL_CONTENT_URI else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
      val file = name.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
      val values = ContentValues().apply {
        put(MediaStore.Images.Media.DISPLAY_NAME, file)
        put(MediaStore.Images.Media.MIME_TYPE, mime)
        put(MediaStore.Images.Media.RELATIVE_PATH, "$folder/${getString(R.string.app_name)}")
        put(MediaStore.Images.Media.IS_PENDING, 1)
      }
      val resolver = contentResolver
      val uri = resolver.insert(media, values) ?: return false
      return try {
        resolver.openOutputStream(uri)?.use { it.write(bytes) } ?: throw java.io.IOException("no stream")
        resolver.update(uri, ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }, null, null)
        true
      } catch (e: java.io.IOException) {
        resolver.delete(uri, null, null)
        false
      }
    }
  }

  // The page saves a document the assistant made (Word, PDF, Markdown) into Download/<app name>.
  inner class Files {
    @JavascriptInterface
    fun save(dataUrl: String, name: String, mime: String): Boolean {
      // shortcut: Android 9 and older would need the storage permission, so they get no save.
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return false
      if (mime !in FILE_TYPES) return false
      val prefix = "data:$mime;base64,"
      if (!dataUrl.startsWith(prefix)) return false
      val bytes = try { Base64.decode(dataUrl.substring(prefix.length), Base64.DEFAULT) } catch (e: IllegalArgumentException) { return false }
      if (bytes.size > MAX_BYTES) return false
      val file = name.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_").trimStart('.').take(120).ifBlank { "document" }
      val values = ContentValues().apply {
        put(MediaStore.Downloads.DISPLAY_NAME, file)
        put(MediaStore.Downloads.MIME_TYPE, mime)
        put(MediaStore.Downloads.RELATIVE_PATH, "Download/${getString(R.string.app_name)}")
        put(MediaStore.Downloads.IS_PENDING, 1)
      }
      val resolver = contentResolver
      val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: return false
      return try {
        resolver.openOutputStream(uri)?.use { it.write(bytes) } ?: throw java.io.IOException("no stream")
        resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        true
      } catch (e: java.io.IOException) {
        resolver.delete(uri, null, null)
        false
      }
    }
  }

  companion object {
    const val OPEN = "open"
    const val ASK_MIC = "ask_mic"
    private const val MIC_REQUEST = 7301
    private val CHAT = Regex("^/chat/[A-Za-z0-9_-]{1,64}$")
    // What the engine's document route serves; the page saves nothing else here.
    private val FILE_TYPES = setOf(
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      "application/pdf",
      "text/markdown",
    )
    private const val MAX_BYTES = 20 * 1024 * 1024
  }
}
