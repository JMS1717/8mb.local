package com.jms1717.eightmblocal.compression

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ContentValues
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import androidx.media3.common.util.UnstableApi
import com.jms1717.eightmblocal.MainActivity
import com.jms1717.eightmblocal.history.CompressionHistory
import com.jms1717.eightmblocal.history.HistoryDatabase
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@UnstableApi
class CompressionService : Service(), CompressionListener {
    enum class StatusSeverity { NORMAL, WARNING, ERROR }

    data class UiState(
        val running: Boolean = false,
        val progress: Int = 0,
        val message: String = "Choose a video to begin",
        val severity: StatusSeverity = StatusSeverity.NORMAL,
        val batchIndex: Int = 0,
        val batchTotal: Int = 0,
        val currentItemName: String? = null,
        val lastOutputUri: String? = null,
        val lastOutputAudio: Boolean = false,
        val completedCount: Int = 0,
        val failedCount: Int = 0,
        val overTargetCount: Int = 0,
        val historyVersion: Int = 0,
        val statusSeq: Int = 0,
    )

    private data class QueuedItem(
        val inputUri: Uri,
        val displayName: String,
        val explicitOutputUri: Uri?,
        val mediaStoreOutput: Boolean,
    )

    private val mainHandler = Handler(Looper.getMainLooper())
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var engine: CompressionEngine? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private lateinit var baseRequest: CompressionRequest
    private var currentRequest: CompressionRequest? = null
    private var currentItem: QueuedItem? = null
    private var currentMediaStoreOutput = false
    private val pendingQueue = ArrayDeque<QueuedItem>()
    private val failedItems = mutableListOf<String>()
    private var totalItems = 0
    private var currentIndex = 0
    private var succeededCount = 0
    private var overTargetCount = 0
    private var lastSuccessUri: Uri? = null
    private var activeRun = false
    private var finished = false

    override fun onCreate() {
        super.onCreate()
        val channel = NotificationChannel(CHANNEL_ID, "Video compression", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        sweepStaleTempFiles()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_CANCEL) {
            pendingQueue.clear()
            val activeEngine = engine
            if (activeEngine != null) {
                activeEngine.cancel()
            } else if (!finished) {
                onCancelled()
            }
            return START_NOT_STICKY
        }
        if (activeRun && !finished) {
            return START_NOT_STICKY
        }

        val items = parseQueuedItems(intent)
        if (items.isEmpty() || intent == null) {
            enterForeground(notification(0, "Invalid compression request"))
            finished = true
            activeRun = false
            updateUi {
                it.copy(
                    running = false,
                    progress = 0,
                    message = "Invalid compression request",
                    severity = StatusSeverity.ERROR,
                    batchIndex = 0,
                    batchTotal = 0,
                    currentItemName = null,
                )
            }
            broadcast("error", 0, "Invalid compression request")
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
            return START_NOT_STICKY
        }

        val first = items.first()
        baseRequest = CompressionRequest(
            inputUri = first.inputUri,
            outputUri = first.explicitOutputUri ?: Uri.EMPTY,
            targetMb = intent.getDoubleExtra(EXTRA_TARGET_MB, AndroidDefaults.TARGET_MB),
            videoBitrateOverride = intent.getIntExtra(EXTRA_VIDEO_KBPS, 0).takeIf { it > 0 }?.times(1000),
            videoMime = intent.getStringExtra(EXTRA_VIDEO_MIME) ?: "video/avc",
            maxHeight = intent.getIntExtra(EXTRA_MAX_HEIGHT, 0).takeIf { it > 0 },
            autoResolution = intent.getBooleanExtra(EXTRA_AUTO_RESOLUTION, AndroidDefaults.AUTO_RESOLUTION),
            minAutoHeight = intent.getIntExtra(EXTRA_MIN_AUTO_HEIGHT, AndroidDefaults.MIN_AUTO_HEIGHT),
            maxFps = intent.getIntExtra(EXTRA_MAX_FPS, 0).takeIf { it > 0 },
            audioBitrate = intent.getIntExtra(EXTRA_AUDIO_KBPS, AndroidDefaults.AUDIO_KBPS).coerceIn(32, 320) * 1000,
            autoAudioBitrate = intent.getBooleanExtra(EXTRA_AUTO_AUDIO_BITRATE, AndroidDefaults.AUTO_AUDIO_BITRATE),
            audioMime = intent.getStringExtra(EXTRA_AUDIO_MIME) ?: AndroidDefaults.AUDIO_MIME,
            keepAudio = intent.getBooleanExtra(EXTRA_KEEP_AUDIO, true),
            audioOnly = intent.getBooleanExtra(EXTRA_AUDIO_ONLY, false),
            allowSoftwareFallback = intent.getBooleanExtra(EXTRA_ALLOW_SOFTWARE_FALLBACK, true),
            trimStartMs = intent.getLongExtra(EXTRA_TRIM_START_MS, 0L),
            trimEndMs = intent.getLongExtra(EXTRA_TRIM_END_MS, -1L).takeIf { it >= 0 },
        )

        pendingQueue.clear()
        pendingQueue.addAll(items)
        failedItems.clear()
        totalItems = items.size
        currentIndex = 0
        succeededCount = 0
        overTargetCount = 0
        lastSuccessUri = null
        currentRequest = null
        currentItem = null
        currentMediaStoreOutput = false
        finished = false
        activeRun = true

        val startMessage = if (totalItems > 1) {
            "Starting batch (1/$totalItems)…"
        } else {
            "Detecting hardware codecs…"
        }
        enterForeground(notification(0, startMessage))
        acquireWakeLock()
        updateUi {
            it.copy(
                running = true,
                progress = 0,
                message = startMessage,
                severity = StatusSeverity.NORMAL,
                batchIndex = 1,
                batchTotal = totalItems,
                currentItemName = first.displayName,
                lastOutputUri = null,
                lastOutputAudio = baseRequest.audioOnly,
                completedCount = 0,
                failedCount = 0,
                overTargetCount = 0,
            )
        }
        mainHandler.post { startNextQueuedItem() }
        return START_NOT_STICKY
    }

    private fun parseQueuedItems(intent: Intent?): List<QueuedItem> {
        if (intent == null) return emptyList()
        val batchUris = intent.getStringArrayListExtra(EXTRA_BATCH_INPUTS)
        if (!batchUris.isNullOrEmpty()) {
            val batchNames = intent.getStringArrayListExtra(EXTRA_BATCH_NAMES).orEmpty()
            return batchUris.mapIndexedNotNull { index, raw ->
                val uri = runCatching { Uri.parse(raw) }.getOrNull() ?: return@mapIndexedNotNull null
                val name = batchNames.getOrNull(index)?.takeIf { it.isNotBlank() } ?: "video_${index + 1}"
                QueuedItem(
                    inputUri = uri,
                    displayName = name,
                    explicitOutputUri = null,
                    mediaStoreOutput = true,
                )
            }
        }
        val input = intent.getStringExtra(EXTRA_INPUT)?.let(Uri::parse) ?: return emptyList()
        val output = intent.getStringExtra(EXTRA_OUTPUT)?.let(Uri::parse) ?: return emptyList()
        val mediaStore = intent.getBooleanExtra(EXTRA_MEDIASTORE_OUTPUT, false)
        val displayName = intent.getStringExtra(EXTRA_DISPLAY_NAME).orEmpty().ifBlank { "Selected video" }
        return listOf(
            QueuedItem(
                inputUri = input,
                displayName = displayName,
                explicitOutputUri = output,
                mediaStoreOutput = mediaStore,
            ),
        )
    }

    private fun startNextQueuedItem() {
        if (finished) return
        if (pendingQueue.isEmpty()) {
            finishBatch()
            return
        }
        engine?.release(notifyCancelled = false)
        engine = null

        val next = pendingQueue.removeFirst()
        currentIndex += 1
        currentItem = next
        currentMediaStoreOutput = next.mediaStoreOutput

        val resolvedOutput = next.explicitOutputUri ?: if (Build.VERSION.SDK_INT >= 29) {
            runCatching {
                createMediaStoreOutput(
                    this,
                    outputFileNameFor(next.displayName, baseRequest.audioOnly),
                    baseRequest.audioOnly,
                )
            }.getOrNull()
        } else {
            null
        }

        if (resolvedOutput == null) {
            val reason = if (Build.VERSION.SDK_INT < 29) {
                "Automatic batch output requires Android 10+"
            } else {
                "Could not create media output"
            }
            recordItemFailure(next, reason)
            return
        }

        val itemRequest = baseRequest.copy(
            inputUri = next.inputUri,
            outputUri = resolvedOutput,
        )
        currentRequest = itemRequest

        val prefix = batchPrefix()
        val itemMessage = "${prefix}Starting ${next.displayName}…"
        notifyProgress(0, itemMessage)
        updateUi {
            it.copy(
                running = true,
                progress = 0,
                message = itemMessage,
                severity = StatusSeverity.NORMAL,
                batchIndex = currentIndex,
                batchTotal = totalItems,
                currentItemName = next.displayName,
                completedCount = succeededCount,
                failedCount = failedItems.size,
                overTargetCount = overTargetCount,
            )
        }
        broadcast("running", 0, itemMessage)

        val nextEngine = CompressionEngine(this, this)
        engine = nextEngine
        nextEngine.start(itemRequest)
    }

    private fun recordItemFailure(item: QueuedItem, message: String) {
        deletePendingOutput()
        currentRequest = null
        failedItems += "${item.displayName}: $message"
        if (totalItems > 1 && pendingQueue.isNotEmpty()) {
            val skipMsg = "${batchPrefix()}Skipped ${item.displayName} ($message); continuing…"
            notifyProgress(0, skipMsg)
            updateUi {
                it.copy(
                    running = true,
                    progress = 0,
                    message = skipMsg,
                    severity = StatusSeverity.WARNING,
                    failedCount = failedItems.size,
                )
            }
            broadcast("running", 0, skipMsg)
            mainHandler.post { startNextQueuedItem() }
        } else {
            finishBatch(lastError = message)
        }
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        if (!finished) {
            finished = true
            activeRun = false
            pendingQueue.clear()
            engine?.release(notifyCancelled = false)
            engine = null
            deletePendingOutput()
            val message = "Compression timed out due to system foreground service limit"
            updateUi {
                it.copy(
                    running = false,
                    progress = 0,
                    message = message,
                    severity = StatusSeverity.ERROR,
                    batchIndex = 0,
                    batchTotal = 0,
                    currentItemName = null,
                )
            }
            broadcast("error", 0, message)
        }
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(startId)
    }

    override fun onProgress(percent: Int, encoder: String, hardware: Boolean) {
        if (finished) return
        val label = when {
            baseRequest.audioOnly -> "Audio: $encoder"
            hardware -> "Hardware: $encoder"
            else -> "Software fallback: $encoder"
        }
        val fullMessage = "${batchPrefix()}$label"
        notifyProgress(percent, fullMessage)
        updateUi {
            it.copy(
                running = true,
                progress = percent,
                message = fullMessage,
                severity = StatusSeverity.NORMAL,
                batchIndex = currentIndex,
                batchTotal = totalItems,
                currentItemName = currentItem?.displayName,
            )
        }
        broadcast("running", percent, fullMessage)
    }

    override fun onComplete(result: CompressionResult) {
        if (finished) return
        val completedRequest = currentRequest ?: baseRequest
        if (currentMediaStoreOutput && Build.VERSION.SDK_INT >= 29) {
            contentResolver.update(
                result.outputUri,
                ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) },
                null,
                null,
            )
        }
        currentRequest = null
        succeededCount += 1
        if (result.targetMissed) {
            overTargetCount += 1
        }
        lastSuccessUri = result.outputUri
        val hasMoreItems = pendingQueue.isNotEmpty()
        val historyStatus = if (result.targetMissed) "over_target" else "completed"

        scope.launch {
            try {
                HistoryDatabase.get(this@CompressionService).history().insert(
                    CompressionHistory(
                        createdAt = System.currentTimeMillis(),
                        outputUri = result.outputUri.toString(),
                        targetMb = completedRequest.targetMb,
                        actualBytes = result.actualBytes,
                        requestedMime = result.requestedMime,
                        actualEncoder = result.actualEncoder,
                        hardwareUsed = result.hardwareUsed,
                        fallbackOccurred = result.fallbackOccurred,
                        status = historyStatus,
                    ),
                )
            } finally {
                withContext(Dispatchers.Main) {
                    if (finished) return@withContext
                    updateUi {
                        it.copy(
                            lastOutputUri = result.outputUri.toString(),
                            lastOutputAudio = completedRequest.audioOnly,
                            completedCount = succeededCount,
                            overTargetCount = overTargetCount,
                            historyVersion = it.historyVersion + 1,
                        )
                    }
                    if (hasMoreItems) {
                        startNextQueuedItem()
                    } else {
                        finishBatch(lastResult = result)
                    }
                }
            }
        }
    }

    override fun onError(message: String) {
        if (finished) return
        val item = currentItem ?: QueuedItem(baseRequest.inputUri, "Selected video", null, currentMediaStoreOutput)
        recordItemFailure(item, message)
    }

    override fun onCancelled() {
        if (finished) return
        finished = true
        activeRun = false
        pendingQueue.clear()
        deletePendingOutput()
        currentRequest = null
        val cancelMessage = if (totalItems > 1 && succeededCount > 0) {
            "Batch cancelled ($succeededCount/$totalItems saved)"
        } else {
            "Compression cancelled"
        }
        updateUi {
            it.copy(
                running = false,
                progress = 0,
                message = cancelMessage,
                severity = StatusSeverity.NORMAL,
                batchIndex = 0,
                batchTotal = 0,
                currentItemName = null,
                completedCount = succeededCount,
                failedCount = failedItems.size,
                overTargetCount = overTargetCount,
            )
        }
        broadcast("cancelled", 0, cancelMessage)
        engine?.release(notifyCancelled = false)
        engine = null
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun finishBatch(lastResult: CompressionResult? = null, lastError: String? = null) {
        if (finished) return
        finished = true
        activeRun = false
        pendingQueue.clear()
        currentRequest = null

        val finalState: String
        val finalProgress: Int
        val finalMessage: String
        val finalSeverity: StatusSeverity
        val targetMissedFlag: Boolean

        if (totalItems <= 1) {
            if (succeededCount == 1 && lastResult != null) {
                finalState = "completed"
                finalProgress = 100
                targetMissedFlag = lastResult.targetMissed
                val encoderLabel = if (baseRequest.audioOnly) {
                    lastResult.actualEncoder
                } else {
                    "${if (lastResult.hardwareUsed) "Hardware" else "Software"}: ${lastResult.actualEncoder}"
                }
                if (lastResult.targetMissed) {
                    finalMessage = SizePlanner.formatOverTargetMessage(
                        actualBytes = lastResult.actualBytes,
                        targetMb = baseRequest.targetMb,
                        hitBitrateFloor = lastResult.hitBitrateFloor,
                        encoderLabel = encoderLabel,
                    )
                    finalSeverity = StatusSeverity.WARNING
                } else {
                    finalMessage = if (baseRequest.audioOnly) {
                        "Saved audio • ${lastResult.actualEncoder}"
                    } else {
                        "Saved • $encoderLabel"
                    }
                    finalSeverity = StatusSeverity.NORMAL
                }
            } else {
                finalState = "error"
                finalProgress = 0
                targetMissedFlag = false
                finalMessage = lastError ?: "Compression failed"
                finalSeverity = StatusSeverity.ERROR
            }
        } else {
            targetMissedFlag = overTargetCount > 0
            when {
                succeededCount == 0 -> {
                    finalState = "error"
                    finalProgress = 0
                    finalSeverity = StatusSeverity.ERROR
                    val firstReason = failedItems.firstOrNull() ?: lastError ?: "Unknown error"
                    finalMessage = "Batch failed (0/$totalItems saved) — $firstReason"
                }
                failedItems.isNotEmpty() -> {
                    finalState = "completed"
                    finalProgress = 100
                    finalSeverity = StatusSeverity.WARNING
                    val overNote = if (overTargetCount > 0) {
                        ", $overTargetCount over target (lower resolution or trim)"
                    } else {
                        ""
                    }
                    finalMessage = "Batch finished: $succeededCount/$totalItems saved$overNote, " +
                        "${failedItems.size} skipped (${failedItems.first()})"
                }
                overTargetCount > 0 -> {
                    finalState = "completed"
                    finalProgress = 100
                    finalSeverity = StatusSeverity.WARNING
                    finalMessage = "Batch completed: $succeededCount/$totalItems saved " +
                        "($overTargetCount over target — try lowering resolution or trimming)"
                }
                else -> {
                    finalState = "completed"
                    finalProgress = 100
                    finalSeverity = StatusSeverity.NORMAL
                    finalMessage = "Batch completed • all $succeededCount outputs saved"
                }
            }
        }

        updateUi {
            it.copy(
                running = false,
                progress = finalProgress,
                message = finalMessage,
                severity = finalSeverity,
                batchIndex = 0,
                batchTotal = 0,
                currentItemName = null,
                lastOutputUri = lastSuccessUri?.toString() ?: it.lastOutputUri,
                lastOutputAudio = if (lastSuccessUri != null) baseRequest.audioOnly else it.lastOutputAudio,
                completedCount = succeededCount,
                failedCount = failedItems.size,
                overTargetCount = overTargetCount,
            )
        }
        broadcast(finalState, finalProgress, finalMessage, lastSuccessUri, targetMissedFlag)
        engine?.release(notifyCancelled = false)
        engine = null
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        if (!finished) {
            finished = true
            activeRun = false
            pendingQueue.clear()
            engine?.release(notifyCancelled = false)
            deletePendingOutput()
            updateUi {
                it.copy(
                    running = false,
                    batchIndex = 0,
                    batchTotal = 0,
                    currentItemName = null,
                )
            }
        } else {
            engine?.release(notifyCancelled = false)
        }
        engine = null
        releaseWakeLock()
        scope.cancel()
        super.onDestroy()
    }

    private fun batchPrefix(): String =
        if (totalItems > 1) "[$currentIndex/$totalItems] " else ""

    private fun notifyProgress(progress: Int, message: String) {
        getSystemService(NotificationManager::class.java)
            .notify(NOTIFICATION_ID, notification(progress, message))
    }

    private fun enterForeground(notification: android.app.Notification) {
        val foregroundType = if (Build.VERSION.SDK_INT >= 35) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING
        } else {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
        }
        if (Build.VERSION.SDK_INT >= 29) {
            // ServiceCompat currently masks the API 35 media-processing bit to
            // "none", which Android 16 rejects. Call the platform API directly.
            startForeground(NOTIFICATION_ID, notification, foregroundType)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun acquireWakeLock() {
        runCatching {
            val powerManager = getSystemService(PowerManager::class.java)
            val lock = wakeLock ?: powerManager.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "8mblocal:compression",
            ).apply {
                setReferenceCounted(false)
                wakeLock = this
            }
            if (!lock.isHeld) {
                lock.acquire(WAKE_LOCK_TIMEOUT_MS)
            }
        }
    }

    private fun releaseWakeLock() {
        runCatching {
            wakeLock?.let { if (it.isHeld) it.release() }
        }
        wakeLock = null
    }

    private fun sweepStaleTempFiles() {
        if (engine != null) return
        runCatching {
            cacheDir.listFiles()?.forEach { file ->
                if (file.isFile &&
                    file.name.startsWith("8mblocal-") &&
                    (file.name.endsWith(".mp4") || file.name.endsWith(".m4a"))
                ) {
                    file.delete()
                }
            }
        }
    }

    private fun deletePendingOutput() {
        val req = currentRequest ?: return
        if (currentMediaStoreOutput) {
            runCatching { contentResolver.delete(req.outputUri, null, null) }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun notification(progress: Int, message: String) = NotificationCompat.Builder(this, CHANNEL_ID)
        .setSmallIcon(com.jms1717.eightmblocal.R.drawable.ic_notification)
        .setContentTitle(
            if (totalItems > 1) "8mb.local (${currentIndex.coerceAtLeast(1)}/$totalItems)" else "8mb.local",
        )
        .setContentText(message)
        .setProgress(100, progress, progress == 0)
        .setOngoing(true)
        .setContentIntent(
            PendingIntent.getActivity(
                this,
                0,
                Intent(this, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ),
        )
        .addAction(
            android.R.drawable.ic_menu_close_clear_cancel,
            "Cancel",
            PendingIntent.getService(
                this,
                1,
                Intent(this, CompressionService::class.java).setAction(ACTION_CANCEL),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ),
        )
        .build()

    private fun broadcast(
        state: String,
        progress: Int,
        message: String,
        output: Uri? = null,
        targetMissed: Boolean = false,
    ) {
        sendBroadcast(
            Intent(ACTION_STATUS)
                .setPackage(packageName)
                .putExtra(EXTRA_STATE, state)
                .putExtra(EXTRA_PROGRESS, progress)
                .putExtra(EXTRA_MESSAGE, message)
                .putExtra(EXTRA_OUTPUT, output?.toString())
                .putExtra(EXTRA_TARGET_MISSED, targetMissed),
        )
    }

    companion object {
        const val ACTION_STATUS = "com.jms1717.eightmblocal.COMPRESSION_STATUS"
        const val ACTION_CANCEL = "com.jms1717.eightmblocal.CANCEL"
        const val EXTRA_INPUT = "input_uri"
        const val EXTRA_OUTPUT = "output_uri"
        const val EXTRA_DISPLAY_NAME = "display_name"
        const val EXTRA_BATCH_INPUTS = "batch_inputs"
        const val EXTRA_BATCH_NAMES = "batch_names"
        const val EXTRA_MEDIASTORE_OUTPUT = "mediastore_output"
        const val EXTRA_TARGET_MB = "target_mb"
        const val EXTRA_VIDEO_KBPS = "video_kbps"
        const val EXTRA_VIDEO_MIME = "video_mime"
        const val EXTRA_MAX_HEIGHT = "max_height"
        const val EXTRA_AUTO_RESOLUTION = "auto_resolution"
        const val EXTRA_MIN_AUTO_HEIGHT = "min_auto_height"
        const val EXTRA_MAX_FPS = "max_fps"
        const val EXTRA_AUDIO_KBPS = "audio_kbps"
        const val EXTRA_AUTO_AUDIO_BITRATE = "auto_audio_bitrate"
        const val EXTRA_AUDIO_MIME = "audio_mime"
        const val EXTRA_KEEP_AUDIO = "keep_audio"
        const val EXTRA_AUDIO_ONLY = "audio_only"
        const val EXTRA_ALLOW_SOFTWARE_FALLBACK = "allow_software_fallback"
        const val EXTRA_TRIM_START_MS = "trim_start_ms"
        const val EXTRA_TRIM_END_MS = "trim_end_ms"
        const val EXTRA_STATE = "state"
        const val EXTRA_PROGRESS = "progress"
        const val EXTRA_MESSAGE = "message"
        const val EXTRA_TARGET_MISSED = "target_missed"
        private const val CHANNEL_ID = "compression"
        private const val NOTIFICATION_ID = 143
        private const val WAKE_LOCK_TIMEOUT_MS = 45 * 60 * 1000L

        private val _uiState = MutableStateFlow(UiState())
        val uiState: StateFlow<UiState> = _uiState.asStateFlow()

        private fun updateUi(transform: (UiState) -> UiState) {
            _uiState.update { current ->
                val next = transform(current)
                next.copy(statusSeq = current.statusSeq + 1)
            }
        }
    }
}
