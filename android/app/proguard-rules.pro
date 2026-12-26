# Keep app entrypoints and public compression/codec APIs exercised by release instrumentation tests.
-keep class com.jms1717.eightmblocal.codec.** { *; }
-keep class com.jms1717.eightmblocal.compression.AndroidDefaults { *; }
-keep class com.jms1717.eightmblocal.compression.CompressionEngine { *; }
-keep class com.jms1717.eightmblocal.compression.CompressionListener { *; }
-keep class com.jms1717.eightmblocal.compression.CompressionRequest { *; }
-keep class com.jms1717.eightmblocal.compression.CompressionResult { *; }
-keep class com.jms1717.eightmblocal.compression.CompressionService { *; }

# AndroidJUnitRunner calls androidx.tracing.Trace, which AGP deduplicates out of androidTest.
-keep class androidx.tracing.** { *; }
