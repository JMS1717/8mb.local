package com.jms1717.eightmblocal.compression

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.annotation.RequiresApi

@RequiresApi(29)
internal fun createMediaStoreOutput(context: Context, requestedName: String, audioOnly: Boolean): Uri? {
    check(Build.VERSION.SDK_INT >= 29)
    val safeName = requestedName.replace(Regex("[^A-Za-z0-9._ -]"), "_")
    val values = ContentValues().apply {
        put(MediaStore.MediaColumns.DISPLAY_NAME, safeName)
        put(MediaStore.MediaColumns.MIME_TYPE, if (audioOnly) "audio/mp4" else "video/mp4")
        put(
            MediaStore.MediaColumns.RELATIVE_PATH,
            "${if (audioOnly) Environment.DIRECTORY_MUSIC else Environment.DIRECTORY_DCIM}/8mb.local",
        )
        put(MediaStore.MediaColumns.IS_PENDING, 1)
    }
    val collection = if (audioOnly) {
        MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
    } else {
        MediaStore.Video.Media.EXTERNAL_CONTENT_URI
    }
    return context.contentResolver.insert(collection, values)
}

internal fun outputFileNameFor(inputName: String, audioOnly: Boolean): String {
    val base = inputName.substringBeforeLast('.').ifBlank { "video" }
    return "${base}_8mblocal.${if (audioOnly) "m4a" else "mp4"}"
}
