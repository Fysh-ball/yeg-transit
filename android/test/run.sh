#!/bin/bash
# Checks of the widget's wording and the leave-now alarm's times (no device). Exit 0 = pass. Output goes to /tmp/widget-test.
set -euo pipefail
cd "$(dirname "$0")/.."
SDK=$HOME/Android/Sdk
if [[ ! -x "$SDK/build-tools/35.0.0/aapt2" ]]; then SDK=$ANDROID_HOME; fi
JAR=$SDK/platforms/android-35/android.jar
if grep -n '"Not live' src/site/fysh/bus/BusWidget.java src/site/fysh/bus/WidgetRows.java; then echo "FAIL the widget says Not live: a scheduled time is faded, without words (owner, 2026-12-28)"; exit 1; fi
rm -rf /tmp/widget-test  # a compile error must fail, not run the last classes
mkdir -p /tmp/widget-test
BT=$SDK/build-tools/35.0.0
"$BT/aapt2" compile --dir res -o /tmp/widget-test/res.zip
"$BT/aapt2" link -o /tmp/widget-test/u.apk -I "$JAR" --manifest AndroidManifest.xml --java /tmp/widget-test/gen \
  --min-sdk-version 26 --target-sdk-version 34 /tmp/widget-test/res.zip
javac --release 11 -classpath "$JAR" -d /tmp/widget-test $(find /tmp/widget-test/gen -name "*.java") src/site/fysh/bus/*.java test/*.java 2>&1 | grep -v '^Note:' | head -20 || true
java -cp "$JAR:/tmp/widget-test" site.fysh.bus.WidgetStaleTest
java -cp "$JAR:/tmp/widget-test" site.fysh.bus.WidgetRowsTest
java -cp "$JAR:/tmp/widget-test" site.fysh.bus.LeaveTimeTest
java -cp "$JAR:/tmp/widget-test" site.fysh.bus.WidgetFitTest
