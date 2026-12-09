package com.openjarvis.staff

import java.io.File
import java.security.MessageDigest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

// The check between the door's download and Android's installer: a file the manifest does not
// describe (cut short, replaced, corrupted) is never installed.
class ApkTest {
  private fun apk(bytes: ByteArray): File = File.createTempFile("update", ".apk").apply { writeBytes(bytes); deleteOnExit() }
  private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

  private val real = ByteArray(200_000) { (it * 31).toByte() }

  @Test fun theFileTheManifestNamesPasses() {
    assertNull(Apk.mismatch(apk(real), real.size.toLong(), sha(real)))
  }

  @Test fun aHashMismatchIsRefused() {
    val other = real.copyOf().also { it[100] = (it[100] + 1).toByte() }
    assertEquals("the download does not match the door's checksum", Apk.mismatch(apk(other), real.size.toLong(), sha(real)))
  }

  @Test fun aShortDownloadIsRefused() {
    val cut = real.copyOf(150_000)
    assertEquals("the download is 150000 bytes, the door said 200000", Apk.mismatch(apk(cut), real.size.toLong(), sha(real)))
  }

  @Test fun onlyALowercaseSha256IsTaken() {
    assertTrue(Apk.isSha256(sha(real)))
    assertFalse(Apk.isSha256(sha(real).uppercase()))
    assertFalse(Apk.isSha256(""))
    assertFalse(Apk.isSha256("abc"))
  }
}
