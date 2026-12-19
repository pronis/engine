package com.openjarvis.staff

import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject

// One tap updates the app, as the Belfry app does: the APK the door names is downloaded here,
// checked against the size and SHA-256 its manifest gives (guest-updates.py android), and handed to
// Android's PackageInstaller in a session. Android then asks the person to confirm and checks the
// APK is signed with this app's key, so only an update of this same app can be installed. The page
// starts it (HaiUpdate.install, src/lib/androidUpdate.ts) and hears back through `pronis-update`
// events: permission, downloading, installing, failed.
class UpdateInstaller(private val activity: Activity, private val tell: (JSONObject) -> Unit) {
  private val client = OkHttpClient()

  fun install(url: String, sha256: String, size: Long) {
    if (!(url.contains("/updates/") || url.startsWith(RELEASE_FILES)) || !url.endsWith(".apk") || size <= 0 || !Apk.isSha256(sha256)) {
      return fail("The update is not one this app installs.")
    }
    // Android 8 and later ask once, in the system settings, before an app may install anything.
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !activity.packageManager.canRequestPackageInstalls()) {
      say("permission", "Allow installing updates for this app, then tap Update again.")
      activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}")))
      return
    }
    say("downloading", "")
    Thread {
      val file = File(activity.cacheDir, "update.apk")
      try {
        file.delete()
        client.newCall(Request.Builder().url(url).build()).execute().use { res ->
          if (!res.isSuccessful) throw IOException("the door answered ${res.code}")
          val body = res.body ?: throw IOException("the door sent nothing")
          file.outputStream().use { out -> body.byteStream().copyTo(out) }
        }
        val why = Apk.mismatch(file, size, sha256)
        if (why != null) throw IOException(why)
        val info = activity.packageManager.getPackageArchiveInfo(file.path, 0)
        if (info?.packageName != activity.packageName) throw IOException("the file is not an update of this app")
        say("installing", "")
        commit(file)
      } catch (e: IOException) {
        fail("The update was not installed: ${e.message}")
      } catch (e: IllegalArgumentException) {
        fail("The update was not installed: ${e.message}")
      } finally {
        file.delete()
      }
    }.start()
  }

  private fun commit(file: File) {
    val installer = activity.packageManager.packageInstaller
    val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
    params.setAppPackageName(activity.packageName)
    val id = installer.createSession(params)
    installer.openSession(id).use { session ->
      session.openWrite("base.apk", 0, file.length()).use { out ->
        file.inputStream().use { it.copyTo(out) }
        session.fsync(out)
      }
      // The installer reports through a broadcast; it must be mutable from Android 12 on, so the
      // system can add the status and the confirmation intent to it.
      val flags = PendingIntent.FLAG_UPDATE_CURRENT or
        (if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) PendingIntent.FLAG_MUTABLE else 0)
      val done = PendingIntent.getBroadcast(activity, id,
        Intent(activity, UpdateReceiver::class.java).setPackage(activity.packageName), flags)
      session.commit(done.intentSender)
    }
  }

  private fun say(state: String, detail: String) = tell(JSONObject().put("state", state).put("detail", detail))
  private fun fail(detail: String) = say("failed", detail)

  companion object {
    // A public build's updates: the project's GitHub releases (src/lib/androidUpdate.ts).
    const val RELEASE_FILES = "https://github.com/pronis/engine/releases/download/"
    const val RELEASE_MANIFEST = "https://github.com/pronis/engine/releases/latest/download/android.json"

    // GitHub sends release files without CORS headers, so the page cannot fetch the manifest itself.
    // Only that one URL is read; the answer is the body, or "" when it fails.
    fun manifest(): String = try {
      OkHttpClient().newCall(Request.Builder().url(RELEASE_MANIFEST).header("Cache-Control", "no-cache").build()).execute().use { res ->
        if (res.isSuccessful) res.body?.string()?.take(65536) ?: "" else ""
      }
    } catch (e: IOException) {
      ""
    }

    // The page of the running app, to hear how the install ended (UpdateReceiver).
    @Volatile var listener: ((JSONObject) -> Unit)? = null
  }
}

/** The installer's answer: confirm with the person, or say why it did not install. */
class UpdateReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
      PackageInstaller.STATUS_PENDING_USER_ACTION -> {
        @Suppress("DEPRECATION")
        val confirm = (if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
          else intent.getParcelableExtra(Intent.EXTRA_INTENT)) ?: return
        context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
      }
      // Installed: Android stops this app and the new version starts at the next tap.
      PackageInstaller.STATUS_SUCCESS -> {}
      else -> UpdateInstaller.listener?.invoke(JSONObject().put("state", "failed")
        .put("detail", "The update was not installed: ${intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "cancelled"}"))
    }
  }
}

/** The manifest's promise about the file: its size and SHA-256. Pure, for ApkTest. */
object Apk {
  fun isSha256(s: String) = Regex("^[0-9a-f]{64}$").matches(s)

  /** Why the file is not the one the manifest names, or null when it is. */
  fun mismatch(file: File, size: Long, sha256: String): String? {
    if (file.length() != size) return "the download is ${file.length()} bytes, the door said $size"
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
      val buf = ByteArray(1 shl 16)
      while (true) {
        val n = input.read(buf)
        if (n < 0) break
        digest.update(buf, 0, n)
      }
    }
    val got = digest.digest().joinToString("") { "%02x".format(it) }
    return if (got == sha256) null else "the download does not match the door's checksum"
  }
}
