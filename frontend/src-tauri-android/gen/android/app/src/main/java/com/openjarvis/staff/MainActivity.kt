package com.openjarvis.staff

import android.content.ContentValues
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.WebView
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

  override fun onWebViewCreate(webView: WebView) {
    webView.addJavascriptInterface(Gallery(), "HaiGallery")
  }

  // The page saves a picture into the phone's gallery (Pictures/HAI OS); a WebView ignores <a download>.
  inner class Gallery {
    @JavascriptInterface
    fun save(dataUrl: String, name: String): Boolean {
      // shortcut: Android 9 and older would need the storage permission, so they get no gallery save.
      if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return false
      val match = Regex("^data:image/(png|jpeg);base64,(.+)$").find(dataUrl) ?: return false
      val bytes = try { Base64.decode(match.groupValues[2], Base64.DEFAULT) } catch (e: IllegalArgumentException) { return false }
      if (bytes.size > MAX_BYTES) return false
      val mime = "image/" + match.groupValues[1]
      val file = name.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
      val values = ContentValues().apply {
        put(MediaStore.Images.Media.DISPLAY_NAME, file)
        put(MediaStore.Images.Media.MIME_TYPE, mime)
        put(MediaStore.Images.Media.RELATIVE_PATH, "Pictures/HAI OS")
        put(MediaStore.Images.Media.IS_PENDING, 1)
      }
      val resolver = contentResolver
      val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return false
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

  companion object {
    private const val MAX_BYTES = 20 * 1024 * 1024
  }
}
