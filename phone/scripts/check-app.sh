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
/usr/libexec/PlistBuddy -c "Print :NSMicrophoneUsageDescription" "$info" > /dev/null || {
  echo "::error::The text that asks for the microphone is missing"
  exit 1
}
[[ -f $app/PrivacyInfo.xcprivacy ]] || {
  echo "::error::Apple's privacy file is missing"
  exit 1
}
# The built-in beep is for the simulator only.
if grep -q "the test could not start" "$app/AfterWords"; then
  echo "::error::This app was built for the simulator test"
  exit 1
fi
echo "The app holds what Apple asks for"
