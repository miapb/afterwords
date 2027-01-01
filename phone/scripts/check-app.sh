#!/usr/bin/env bash
# Checks that a built iPhone app holds what Apple asks for, before it is signed. Usage: scripts/check-app.sh <the .app>
set -euo pipefail

app=$1
info=$app/Info.plist

is() {
  local value
  value=$(/usr/libexec/PlistBuddy -c "Print $1" "$info" 2>&1) || true
  [[ $value == "$2" ]] || {
    echo "::error::$1 in Info.plist is \"$value\", expected \"$2\""
    exit 1
  }
}

is :CFBundleIdentifier app.afterwords.phone
is :MinimumOSVersion 17.0
is :UIBackgroundModes:0 audio
is :ITSAppUsesNonExemptEncryption false
is :UIApplicationSceneManifest:UISceneConfigurations:UIWindowSceneSessionRoleApplication:0:UISceneDelegateClassName TaoSceneDelegate
is :CFBundleIcons:CFBundlePrimaryIcon:CFBundleIconName AppIcon
[[ -f $app/Assets.car ]] || {
  echo "::error::The app has no icon"
  exit 1
}
/usr/libexec/PlistBuddy -c "Print :NSMicrophoneUsageDescription" "$info" > /dev/null || {
  echo "::error::The text that asks for the microphone is missing"
  exit 1
}
[[ -f $app/PrivacyInfo.xcprivacy ]] || {
  echo "::error::Apple's privacy file is missing"
  exit 1
}
[[ -f $app/python/app/meetingnotes/api.py && -d $app/Frameworks/Python.framework ]] || {
  echo "::error::The service or its Python is missing"
  exit 1
}
# It is not on iPhones before iOS 26, where the app would end at once if it asked for it.
program=$(/usr/libexec/PlistBuddy -c "Print :CFBundleExecutable" "$info")
needs=$(otool -L "$app/$program" | grep "FoundationModels.framework" || true)
if [[ -n $needs && $needs != *weak* ]]; then
  echo "::error::The app can't start without Apple's model"
  exit 1
fi
libraries=$(find "$app" -name "*.so" -o -name "*.a" -o -name "*.o" -o -name "*.dylib")
[[ -z $libraries ]] || {
  echo "::error::An iPhone doesn't load these where they lie: $libraries"
  exit 1
}
# Apple's upload tool takes the id of whatever calls itself an app, and Apple refuses a library that needs a newer iOS
# than it says.
for framework in "$app"/Frameworks/*.framework; do
  kind=$(/usr/libexec/PlistBuddy -c "Print :CFBundlePackageType" "$framework/Info.plist")
  says=$(/usr/libexec/PlistBuddy -c "Print :MinimumOSVersion" "$framework/Info.plist")
  name=$(/usr/libexec/PlistBuddy -c "Print :CFBundleExecutable" "$framework/Info.plist")
  needs=$(xcrun vtool -show-build "$framework/$name" | awk '$1 == "minos" { print $2 }' | sort -V | tail -1)
  [[ $kind == FMWK && -n $needs && $(printf '%s\n' "$needs" "$says" | sort -V | tail -1) == "$says" ]] || {
    echo "::error::$framework is a \"$kind\" that says iOS $says and needs \"$needs\""
    exit 1
  }
done
# The built-in beep is for the simulator only. simulator-test.sh checks that its app does hold this text.
if grep -rq "the test starts to record" "$app"; then
  echo "::error::This app was built for the simulator test"
  exit 1
fi
# Info.plist says that the app brings no encryption of its own, so no package may bring one. The names of the packages
# are surer than a look in the finished app, where they are partly taken out.
packages=$(cd "$(dirname "$0")/.." && cargo tree --locked -p afterwords-phone --target aarch64-apple-ios -e normal --prefix none)
if grep -E "^(aws-lc|ring |rustls |openssl)" <<< "$packages"; then
  echo "::error::These packages bring their own encryption, and Info.plist says that the app doesn't"
  exit 1
fi
echo "The app holds what Apple asks for"
