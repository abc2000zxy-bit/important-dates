"""python-for-android hook: register the Java receivers in AndroidManifest.xml
and declare the TTS <queries> entry (needed for text-to-speech on Android 11+).

Buildozer has no 'android.add_receivers' option, so we patch the generated
manifest after p4a creates it and before Gradle packages the APK.
"""
from pathlib import Path

RECEIVERS = """
    <receiver android:name="org.importantdates.AlarmReceiver"
        android:enabled="true"
        android:exported="false" />
    <receiver android:name="org.importantdates.BootReceiver"
        android:enabled="true"
        android:exported="true">
        <intent-filter>
            <action android:name="android.intent.action.BOOT_COMPLETED" />
        </intent-filter>
    </receiver>
"""

QUERIES = """
    <queries>
        <intent>
            <action android:name="android.intent.action.TTS_SERVICE" />
        </intent>
    </queries>
"""


def after_apk_build(toolchain):
    manifest = Path(toolchain._dist.dist_dir) / "src" / "main" / "AndroidManifest.xml"
    text = manifest.read_text(encoding="utf-8")

    if "</application>" not in text or "<application" not in text:
        raise RuntimeError("[hook] <application> not found in " + str(manifest))

    if "org.importantdates.AlarmReceiver" not in text:
        text = text.replace("</application>", RECEIVERS + "</application>", 1)
        print("[hook] AlarmReceiver + BootReceiver added to manifest")
    else:
        print("[hook] receivers already present")

    if "android.intent.action.TTS_SERVICE" not in text:
        text = text.replace("<application", QUERIES + "<application", 1)
        print("[hook] TTS <queries> added to manifest")
    else:
        print("[hook] TTS queries already present")

    manifest.write_text(text, encoding="utf-8")
