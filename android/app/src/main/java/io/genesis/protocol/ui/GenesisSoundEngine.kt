package io.genesis.protocol.ui

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import kotlin.math.PI
import kotlin.math.sin

/**
 * Small original, offline-generated-at-runtime UI tones.
 * No network, copyrighted samples, permissions, or bundled audio assets.
 */
object GenesisSoundEngine {
    private const val SAMPLE_RATE = 22050

    fun playAwakening(context: Context) {
        val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return
        if (audioManager.ringerMode != AudioManager.RINGER_MODE_NORMAL) return

        Thread({
            val durationSeconds = 1.35
            val count = (SAMPLE_RATE * durationSeconds).toInt()
            val samples = ShortArray(count)
            for (i in 0 until count) {
                val t = i.toDouble() / SAMPLE_RATE
                val progress = t / durationSeconds
                val envelope = (kotlin.math.min(1.0, t / 0.12) *
                    kotlin.math.min(1.0, (durationSeconds - t) / 0.28)).coerceAtLeast(0.0)
                val sweep = 180.0 + 520.0 * progress
                val fundamental = sin(2.0 * PI * sweep * t)
                val overtone = 0.32 * sin(2.0 * PI * (sweep * 1.503) * t)
                val lowCore = 0.20 * sin(2.0 * PI * 72.0 * t)
                val value = ((fundamental + overtone + lowCore) * envelope * 0.20 * Short.MAX_VALUE)
                samples[i] = value.toInt().coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt()).toShort()
            }

            val format = AudioFormat.Builder()
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setSampleRate(SAMPLE_RATE)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .build()
            val attributes = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()

            var track: AudioTrack? = null
            try {
                track = AudioTrack.Builder()
                    .setAudioAttributes(attributes)
                    .setAudioFormat(format)
                    .setTransferMode(AudioTrack.MODE_STATIC)
                    .setBufferSizeInBytes(samples.size * 2)
                    .build()
                if (track.state == AudioTrack.STATE_INITIALIZED) {
                    track.write(samples, 0, samples.size)
                    track.play()
                    val playbackMs = (durationSeconds * 1000).toLong()
                    Thread.sleep(playbackMs + 80)
                }
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
            } catch (_: RuntimeException) {
                // Audio is an enhancement; never let it interrupt app startup.
            } finally {
                track?.let {
                    try { it.stop() } catch (_: IllegalStateException) { }
                    it.release()
                }
            }
        }, "genesis-awakening-sound").start()
    }
}
